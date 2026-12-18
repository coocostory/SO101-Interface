# Selecting the wrist camera on macOS

The live controller uses AVFoundation. The native launcher and camera helper target macOS 13 or later and need the Xcode Command Line Tools to build. The simulator can run without a camera.

## Find the camera ID

From the repository root, use the project Python environment to list the video inputs that macOS reports.

```sh
python3 camera.py --list
```

The first run compiles a helper into `.local/Capture`. Discovery prints a JSON array with an `id`, `name` and `kind` for each device. It does not open a video stream, ask for capture permission or connect to the arm. You can run it before creating `.env`.

If two devices have the same name, compare the list with the wrist camera connected and disconnected while the controller is closed. Copy the exact `id` of the wrist camera into your local `.env` file. Replace the example text below.

```dotenv
SO101_CAMERA_UID=replace-with-the-wrist-camera-id
```

Keep your device IDs, camera names and local configuration private. The live controller requires a nonempty wrist ID. If the device is unavailable, the helper reports an error without switching to another camera. Check the ID again after moving a USB cable to another port.

## Start Space Live

Complete the [physical arm setup](../README.md) before starting the live controller. The next command accesses the connected arm and camera.

```sh
./run.command live-space --manual
```

The terminal prints a local session URL. Keep it private. Confirm that the preview shows the intended wrist view before enabling movement.

For a native window, build the launcher from the repository root.

```sh
./build-space-live.command
```

The build creates a locally signed `RUA Space Live.app` alongside `run.command`. Keep the two together. Opening the app starts its own manual live session. Close any existing session first. The launcher expects the local server on port 8116.

## Add an iPhone view

Make the iPhone available to the Mac as a Continuity Camera. Check that the discovery command reports one additional device whose `kind` is `iphone`. Start the two-camera session from Terminal.

```sh
./run.command live-space --manual --iphone
```

The controller excludes the wrist camera by ID. It declines to choose when zero or multiple iPhone candidates remain. The second view is for observation. Its timestamps use the Mac's frame arrival time, so the two views may differ in latency.

## Troubleshooting

- **Permission denied.** Check camera access for the launcher or terminal in System Settings under Privacy & Security. Reopen the session after granting access.
- **No fresh image.** Check lighting and USB connectivity. The wrist helper filters nearly black images. The receiver discards frames older than 250 ms and frames with future timestamps.
- **Unsupported format.** The wrist stream needs bi-planar 8-bit YUV 4:2:0 output from AVFoundation. It prefers 1080p, then 720p and then the medium preset when available.
- **Build error.** Check that `swiftc` and the macOS SDK are available, and that you can write to the project directory.
