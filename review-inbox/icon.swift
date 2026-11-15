import AppKit

let icons = URL(fileURLWithPath: CommandLine.arguments[1])
for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = points * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
            colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        let transform = NSAffineTransform()
        transform.scale(by: CGFloat(pixels) / 128)
        transform.concat()
        let tile = NSBezierPath(roundedRect: NSRect(x: 7, y: 7, width: 114, height: 114), xRadius: 25, yRadius: 25)
        NSGradient(starting: NSColor(srgbRed: 0.09, green: 0.32, blue: 0.29, alpha: 1),
                   ending: NSColor(srgbRed: 0.20, green: 0.60, blue: 0.51, alpha: 1))!.draw(in: tile, angle: 90)
        let path = NSBezierPath()
        path.move(to: .init(x: 28, y: 55)); path.line(to: .init(x: 40, y: 85))
        path.line(to: .init(x: 88, y: 85)); path.line(to: .init(x: 100, y: 55))
        path.line(to: .init(x: 100, y: 39)); path.line(to: .init(x: 28, y: 39)); path.close()
        path.move(to: .init(x: 29, y: 56)); path.line(to: .init(x: 48, y: 56))
        path.curve(to: .init(x: 80, y: 56), controlPoint1: .init(x: 54, y: 42), controlPoint2: .init(x: 74, y: 42))
        path.line(to: .init(x: 99, y: 56))
        path.lineWidth = 5; path.lineJoinStyle = .round
        NSColor.white.setStroke(); path.stroke()
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 2 ? "@2x" : ""
        try bitmap.representation(using: .png, properties: [:])!.write(to: icons.appendingPathComponent("icon_\(points)x\(points)\(suffix).png"))
    }
}
