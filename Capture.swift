// Shared discovery and video helper. The Python parent owns the lifetime of each stream.
import AVFoundation
import CoreImage
import Foundation

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data(("CAMERA: " + message + "\n").utf8))
    exit(1)
}

func cameras() -> [AVCaptureDevice] {
    var types: [AVCaptureDevice.DeviceType] = [.builtInWideAngleCamera]
    if #available(macOS 14.0, *) {
        types += [.continuityCamera, .external]
    } else {
        types.append(.externalUnknown)
    }
    let discovery = AVCaptureDevice.DiscoverySession(deviceTypes: types, mediaType: .video,
                                                     position: .unspecified)
    var seen = Set<String>()
    return discovery.devices.filter { device in
        return device.isConnected && device.hasMediaType(.video) && !device.uniqueID.isEmpty &&
            seen.insert(device.uniqueID).inserted
    }
}

func listCameras() {
    let entries = cameras().map { device in
        let kind = device.isContinuityCamera ? "iphone" :
            (device.deviceType == .builtInWideAngleCamera ? "builtin" : "external")
        return ["id": device.uniqueID, "name": device.localizedName, "kind": kind]
    }
    do {
        let data = try JSONEncoder().encode(entries)
        try FileHandle.standardOutput.write(contentsOf: data)
    } catch { fail("Could not output camera list.") }
}

func authorize() {
    if AVCaptureDevice.authorizationStatus(for: .video) == .notDetermined {
        let reply = DispatchSemaphore(value: 0)
        AVCaptureDevice.requestAccess(for: .video) { _ in reply.signal() }
        if reply.wait(timeout: .now() + 12) == .timedOut {
            fail("Allow camera access, then try again.")
        }
    }
    guard AVCaptureDevice.authorizationStatus(for: .video) == .authorized else {
        fail("Allow camera access in macOS System Settings > Privacy & Security.")
    }
}

final class Preview: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    private let isWrist: Bool
    private let session = AVCaptureSession()
    private let ci = CIContext(options: [.cacheIntermediates: false])
    private let color = CGColorSpace(name: CGColorSpace.sRGB)!
    private let watchdog = DispatchSource.makeTimerSource(queue: .global())
    private var nextFrame: UInt64 = 0

    init(isWrist: Bool) {
        self.isWrist = isWrist
    }

    func start(_ device: AVCaptureDevice) {
        authorize()
        // A virtual camera or a wireless iPhone can disappear without a final callback.
        watchdog.setEventHandler { fail("No camera image. Check the connection and lighting.") }
        watchdog.schedule(deadline: .now() + 12)
        watchdog.resume()
        let center = NotificationCenter.default
        _ = center.addObserver(forName: AVCaptureDevice.wasDisconnectedNotification,
                               object: device, queue: nil) { _ in fail("Camera disconnected.") }
        _ = center.addObserver(forName: AVCaptureSession.runtimeErrorNotification,
                               object: session, queue: nil) { _ in fail("Camera capture failed.") }
        _ = center.addObserver(forName: AVCaptureSession.wasInterruptedNotification,
                               object: session, queue: nil) { _ in fail("Camera stream interrupted.") }
        guard device.isConnected, let input = try? AVCaptureDeviceInput(device: device),
              session.canAddInput(input) else { fail("Cannot open camera. Check for other apps using it.") }
        session.addInput(input)
        if isWrist && session.canSetSessionPreset(.hd1920x1080) {
            session.sessionPreset = .hd1920x1080
        } else if session.canSetSessionPreset(.hd1280x720) {
            session.sessionPreset = .hd1280x720
        } else if session.canSetSessionPreset(.medium) {
            session.sessionPreset = .medium
        }
        let output = AVCaptureVideoDataOutput()
        output.alwaysDiscardsLateVideoFrames = true
        guard session.canAddOutput(output) else { fail("Camera does not support video output.") }
        session.addOutput(output)
        var formats = [kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
                       kCVPixelFormatType_420YpCbCr8BiPlanarFullRange]
        // The wrist stream uses the luma plane to discard blank startup images.
        if !isWrist { formats.append(kCVPixelFormatType_32BGRA) }
        guard let format = formats.first(where: output.availableVideoPixelFormatTypes.contains)
        else { fail("Camera pixel format unsupported.") }
        output.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: format]
        output.setSampleBufferDelegate(self, queue: DispatchQueue(label: "space.live.frames",
                                                                  autoreleaseFrequency: .workItem))
        if let link = output.connection(with: .video), link.isVideoMirroringSupported {
            link.automaticallyAdjustsVideoMirroring = false
            link.isVideoMirrored = false
        }
        session.startRunning()
        guard session.isRunning else { fail("Could not start camera. Check device access.") }
    }

    private func visible(_ image: CVPixelBuffer) -> Bool {
        guard CVPixelBufferGetPlaneCount(image) >= 1,
              CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess else { return false }
        defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
        guard let raw = CVPixelBufferGetBaseAddressOfPlane(image, 0) else { return false }
        let luma = raw.assumingMemoryBound(to: UInt8.self)
        let pitch = CVPixelBufferGetBytesPerRowOfPlane(image, 0)
        let w = CVPixelBufferGetWidthOfPlane(image, 0), h = CVPixelBufferGetHeightOfPlane(image, 0)
        var lit = 0, samples = 0
        for y in stride(from: 0, to: h, by: 24) {
            for x in stride(from: 0, to: w, by: 24) {
                samples += 1
                if luma[y * pitch + x] > 32 { lit += 1 }
            }
        }
        return lit * 20 > samples
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sample: CMSampleBuffer,
                       from connection: AVCaptureConnection) {
        guard CMSampleBufferDataIsReady(sample), let pixels = CMSampleBufferGetImageBuffer(sample)
        else { return }
        let w = CVPixelBufferGetWidth(pixels), h = CVPixelBufferGetHeight(pixels)
        guard (1...8192).contains(w), (1...8192).contains(h) else { fail("Invalid camera frame size.") }
        let micros: UInt64
        var image = CIImage(cvPixelBuffer: pixels)
        if isWrist {
            // Preserve the original capture time for the wrist freshness checks.
            let pts = CMSampleBufferGetPresentationTimeStamp(sample).seconds
            guard pts.isFinite, pts >= 0, visible(pixels) else { return }
            micros = UInt64(pts * 1_000_000)
        } else {
            // The optional wireless feed can use a different clock. Limit it to 20 Hz.
            let now = DispatchTime.now().uptimeNanoseconds
            guard now >= nextFrame else { return }
            let interval: UInt64 = 50_000_000
            nextFrame = (now - nextFrame >= interval ? now : nextFrame) + interval
            micros = now / 1_000
            let scale = min(1280 / CGFloat(max(w, h)), 720 / CGFloat(min(w, h)))
            if scale < 1 {
                image = image.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
                image = image.cropped(to: CGRect(x: 0, y: 0, width: floor(image.extent.width),
                                                 height: floor(image.extent.height)))
            }
        }
        let quality = CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String)
        guard let jpg = ci.jpegRepresentation(of: image, colorSpace: color, options: [quality: isWrist ? 0.84 : 0.78]),
              (4...8_000_000).contains(jpg.count) else { fail("Could not encode camera frame.") }
        var size = UInt32(jpg.count).bigEndian
        var us = micros.bigEndian
        var header = Data(bytes: &size, count: 4)
        header.append(Data(bytes: &us, count: 8))
        do {
            try FileHandle.standardOutput.write(contentsOf: header)
            try FileHandle.standardOutput.write(contentsOf: jpg)
        } catch { exit(0) }
        watchdog.schedule(deadline: .now() + 5)
    }
}

let parent = getppid()
guard parent > 1 else { exit(0) }
let monitor = DispatchSource.makeProcessSource(identifier: parent, eventMask: .exit, queue: .global())
monitor.setEventHandler { exit(0) }
monitor.resume()
guard getppid() == parent else { exit(0) }

let args = CommandLine.arguments
if args.count == 2 && args[1] == "--list" {
    listCameras()
    exit(0)
}
guard args.count == 3, ["--wrist", "--stream"].contains(args[1]), !args[2].isEmpty
else { fail("Use --list, --wrist UID or --stream UID.") }
guard let wristUID = ProcessInfo.processInfo.environment["SO101_CAMERA_UID"]?
        .trimmingCharacters(in: .whitespacesAndNewlines), !wristUID.isEmpty
else { fail("Set SO101_CAMERA_UID before streaming.") }
let isWrist = args[1] == "--wrist"
guard isWrist == (args[2] == wristUID) else { fail("Camera ID does not match the requested view.") }
guard let camera = cameras().first(where: { $0.uniqueID == args[2] })
else { fail("Selected camera unavailable. Check the UID with python3 camera.py --list.") }
let preview = Preview(isWrist: isWrist)
// Keep the main run loop alive while AVFoundation opens the device off-thread.
RunLoop.main.add(Port(), forMode: .default)
DispatchQueue.global(qos: .userInitiated).async { preview.start(camera) }
RunLoop.main.run()
