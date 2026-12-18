// Core Graphics only. Render the complete icon family without a window.
import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

private let rgb = CGColorSpace(name: CGColorSpace.sRGB)!
private func color(_ hex: Int, _ opacity: CGFloat = 1) -> CGColor {
    CGColor(srgbRed: CGFloat(hex >> 16 & 255) / 255, green: CGFloat(hex >> 8 & 255) / 255,
            blue: CGFloat(hex & 255) / 255, alpha: opacity)
}

private func render(_ size: Int) -> CGImage {
    let g = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8, bytesPerRow: 0,
                      space: rgb, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    let scale = CGFloat(size) / 1024
    let tiny = size <= 32
    g.scaleBy(x: scale, y: scale)
    g.setLineCap(.round)
    g.setLineJoin(.round)
    func line(_ points: [CGPoint], _ ink: CGColor, _ width: CGFloat) {
        g.setStrokeColor(ink)
        g.setLineWidth(width)
        g.addLines(between: points)
        g.strokePath()
    }
    func disk(_ radius: CGFloat, _ ink: CGColor) {
        g.setFillColor(ink)
        g.fillEllipse(in: CGRect(x: -radius, y: -radius, width: 2 * radius, height: 2 * radius))
    }
    let plate = CGPath(roundedRect: CGRect(x: 100, y: 100, width: 824, height: 824),
                       cornerWidth: 198, cornerHeight: 198, transform: nil)
    g.saveGState()
    g.setShadow(offset: CGSize(width: 0, height: -14 * scale), blur: 26 * scale,
                color: color(0x000000, 0.4))
    g.addPath(plate)
    g.fillPath()
    g.restoreGState()
    g.addPath(plate)
    g.clip()
    let gradient = CGGradient(colorsSpace: rgb,
        colors: [color(0x3b4049), color(0x20232a), color(0x121419)] as CFArray, locations: nil)!
    g.drawLinearGradient(gradient, start: CGPoint(x: 310, y: 924),
                         end: CGPoint(x: 710, y: 100), options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
    g.addPath(plate)
    g.setStrokeColor(color(0x999da6, 0.46))
    g.setLineWidth(6)
    g.strokePath()

    // The three visible faces share one projected origin.
    g.translateBy(x: 512, y: 506)
    let radius: CGFloat = 283
    let corners = (0...6).map { i -> CGPoint in
        let a = CGFloat(i) * .pi / 3
        return CGPoint(x: radius * sin(a), y: radius * cos(a))
    }
    for i in 0..<3 {
        let face = [CGPoint.zero] + Array(corners[(2*i)...(2*i+2)])
        g.setFillColor([color(0x454953), color(0x292d35), color(0x545961)][i])
        g.addLines(between: face)
        g.fillPath()
    }
    line(corners, color(0x9da3ae, 0.82), tiny ? 23 : 12)
    g.saveGState()
    g.setShadow(offset: CGSize(width: 0, height: -7 * scale), blur: 12 * scale,
                color: color(0x000000, 0.55))
    for ink in [0xff9147, 0xff7137, 0xff6632] {
        let width: CGFloat = tiny ? 62 : 46
        let shaft = [CGPoint.zero, CGPoint(x: 0, y: 305)]
        let head = [CGPoint(x: -72, y: 241), CGPoint(x: 0, y: 315), CGPoint(x: 72, y: 241)]
        for path in [shaft, head] { line(path, color(0x21170f), width + 16) }
        for path in [shaft, head] { line(path, color(ink), width) }
        g.rotate(by: .pi * 2 / 3)
    }
    g.restoreGState()
    disk(tiny ? 80 : 69, color(0x191a20))
    disk(tiny ? 55 : 49, color(0xfff4e7))
    if !tiny { disk(20, color(0x30343c)) }
    return g.makeImage()!
}

let folder = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let suffix = scale == 2 ? "@2x" : ""
        let file = folder.appendingPathComponent("icon_\(size)x\(size)\(suffix).png")
        guard let destination = CGImageDestinationCreateWithURL(file as CFURL,
            UTType.png.identifier as CFString, 1, nil) else { fatalError("Could not create icon") }
        CGImageDestinationAddImage(destination, render(size * scale), nil)
        guard CGImageDestinationFinalize(destination) else { fatalError("Could not save icon") }
    }
}
