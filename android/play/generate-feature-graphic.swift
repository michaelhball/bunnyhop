// Run from the repository root with: xcrun swift android/play/generate-feature-graphic.swift
// Needs rsvg-convert (Homebrew librsvg). The lettering uses fonts from design/fonts, and the script
// turns it into outlines, so the SVG it writes renders without the fonts.
import CoreText
import Foundation
import ImageIO
import UniformTypeIdentifiers

struct Lettering { let font: String; let size: CGFloat; let tracking: CGFloat; let axes: [String: Double] }

let play = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let root = play.deletingLastPathComponent().deletingLastPathComponent()

let width = 1024.0, height = 500.0
let cream = "#fff3e1"
let tagline = ["hop between mac windows.", "dictate into any app."]
// Fredoka sets the name only, and DM Sans sets the tagline. Each style names a font
// file in design/fonts and sets its variation axes by their four-letter tags.
let wordmarkStyle = Lettering(font: "Fredoka-Variable.ttf", size: 116, tracking: -1, axes: ["wght": 600, "wdth": 100])
let taglineStyle = Lettering(font: "DMSans-Variable.ttf", size: 40, tracking: 0, axes: ["opsz": 24, "wght": 500])

let art = root.appendingPathComponent("design/icons")
let listing = play.appendingPathComponent("listing")
let temporary = FileManager.default.temporaryDirectory.appendingPathComponent("bunnyhop-feature-" + UUID().uuidString)
try FileManager.default.createDirectory(at: temporary, withIntermediateDirectories: true)
defer { try? FileManager.default.removeItem(at: temporary) }
try FileManager.default.createDirectory(at: listing, withIntermediateDirectories: true)

func run(_ tool: String, _ arguments: [String]) throws {
    let task = Process()
    task.executableURL = URL(fileURLWithPath: tool)
    task.arguments = arguments
    try task.run()
    task.waitUntilExit()
    guard task.terminationStatus == 0 else { throw NSError(domain: tool, code: Int(task.terminationStatus)) }
}

func number(_ value: CGFloat) -> String {
    var text = String(format: "%.2f", Double(value))
    while text.hasSuffix("0") { text.removeLast() }
    if text.hasSuffix(".") { text.removeLast() }
    return text == "-0" ? "0" : text
}

func svgPath(_ path: CGPath) -> String {
    var commands: [String] = []
    path.applyWithBlock { pointer in
        let element = pointer.pointee
        func point(_ i: Int) -> String { number(element.points[i].x) + " " + number(element.points[i].y) }
        switch element.type {
        case .moveToPoint: commands.append("M" + point(0))
        case .addLineToPoint: commands.append("L" + point(0))
        case .addQuadCurveToPoint: commands.append("Q" + point(0) + " " + point(1))
        case .addCurveToPoint: commands.append("C" + point(0) + " " + point(1) + " " + point(2))
        case .closeSubpath: commands.append("Z")
        @unknown default: fatalError("Unknown curve instruction")
        }
    }
    return commands.joined()
}

// The bunny is the app icon's artwork, from its first ear to its eye, without the square background.
let icon = try String(contentsOf: art.appendingPathComponent("lift-off.svg"), encoding: .utf8)
guard let first = icon.range(of: "<g id=\"ears\""),
      let close = icon.range(of: "</svg>", options: .backwards) else { fatalError("Unreadable icon") }
let bunny = String(icon[first.lowerBound..<close.lowerBound])
precondition(bunny.contains(cream) && bunny.contains("id=\"eye\"") && !bunny.contains("url(#"))

// Measure the bunny's painted bounds in the icon's 128-unit coordinates.
let probe = temporary.appendingPathComponent("probe.svg"), probePNG = temporary.appendingPathComponent("probe.png")
let unitsPerProbe = 10.0
try """
<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="1280" viewBox="0 0 128 128">\(bunny)</svg>
""".write(to: probe, atomically: true, encoding: .utf8)
try run("/usr/bin/env", ["rsvg-convert", "--width", "1280", "--height", "1280", "--output", probePNG.path, probe.path])

func image(_ url: URL) -> CGImage {
    let source = CGImageSourceCreateWithURL(url as CFURL, nil)!
    return CGImageSourceCreateImageAtIndex(source, 0, nil)!
}

func paintedBounds(_ picture: CGImage) -> CGRect {
    let w = picture.width, h = picture.height
    var pixels = [UInt8](repeating: 0, count: w * h * 4)
    let context = CGContext(data: &pixels, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    context.draw(picture, in: CGRect(x: 0, y: 0, width: w, height: h))
    var minX = w, minY = h, maxX = -1, maxY = -1
    for y in 0..<h { for x in 0..<w where pixels[(y * w + x) * 4 + 3] > 127 {
        minX = min(minX, x); maxX = max(maxX, x); minY = min(minY, y); maxY = max(maxY, y)
    } }
    // The bitmap's first row is the top of the picture.
    return CGRect(x: minX, y: minY, width: maxX - minX + 1, height: maxY - minY + 1)
}

let probeBounds = paintedBounds(image(probePNG))
let bunnyUnits = CGRect(x: probeBounds.minX / unitsPerProbe, y: probeBounds.minY / unitsPerProbe,
                        width: probeBounds.width / unitsPerProbe, height: probeBounds.height / unitsPerProbe)

// Lettering
func axis(_ tag: String) -> Int { tag.unicodeScalars.reduce(0) { $0 << 8 | Int($1.value) } }

func font(_ style: Lettering) -> CTFont {
    let file = style.font.hasPrefix("/") ? URL(fileURLWithPath: style.font)
        : root.appendingPathComponent("design/fonts").appendingPathComponent(style.font)
    guard let descriptors = CTFontManagerCreateFontDescriptorsFromURL(file as CFURL) as? [CTFontDescriptor],
          let face = descriptors.first else { fatalError("Missing font file " + file.path) }
    let axes = Dictionary(uniqueKeysWithValues: style.axes.map { (axis($0.key), $0.value) })
    let descriptor = CTFontDescriptorCreateCopyWithAttributes(
        face, [kCTFontVariationAttribute: axes as NSDictionary] as CFDictionary)
    return CTFontCreateWithFontDescriptor(descriptor, style.size, nil)
}

/// Outlines a line of text with its baseline at y = 0, in SVG's downward y direction.
func outline(_ text: String, _ style: Lettering) -> CGPath {
    let attributes: [NSAttributedString.Key: Any] = [
        NSAttributedString.Key(kCTFontAttributeName as String): font(style),
        NSAttributedString.Key(kCTKernAttributeName as String): style.tracking,
    ]
    let line = CTLineCreateWithAttributedString(NSAttributedString(string: text, attributes: attributes))
    let path = CGMutablePath()
    for run in CTLineGetGlyphRuns(line) as! [CTRun] {
        let runFont = (CTRunGetAttributes(run) as NSDictionary)[kCTFontAttributeName as String] as! CTFont
        let count = CTRunGetGlyphCount(run)
        var glyphs = [CGGlyph](repeating: 0, count: count), positions = [CGPoint](repeating: .zero, count: count)
        CTRunGetGlyphs(run, CFRange(), &glyphs)
        CTRunGetPositions(run, CFRange(), &positions)
        for (glyph, position) in zip(glyphs, positions) {
            guard let shape = CTFontCreatePathForGlyph(runFont, glyph, nil) else { continue }
            path.addPath(shape, transform: CGAffineTransform(a: 1, b: 0, c: 0, d: -1, tx: position.x, ty: -position.y))
        }
    }
    return path
}

let wordmark = outline("bunnyhop", wordmarkStyle)
// Tagline lines sit 1.3 font sizes apart, baseline to baseline, and end at the same x.
let subtitle = CGMutablePath()
for (index, line) in tagline.enumerated() {
    let shape = outline(line, taglineStyle)
    subtitle.addPath(shape, transform: CGAffineTransform(translationX: -shape.boundingBoxOfPath.maxX,
                                                         y: CGFloat(index) * taglineStyle.size * 1.3))
}

// Layout: the bunny leaps toward the name. The group is centred across the graphic and sits
// 6 px above its vertical middle, where it looks centred.
let bunnyHeight = 252.0
let scale = bunnyHeight / bunnyUnits.height
let bunnySize = CGSize(width: bunnyUnits.width * scale, height: bunnyHeight)
let gap = 30.0, taglineGap = 34.0, taglineDrop = 14.0
let wordBox = wordmark.boundingBoxOfPath, tagBox = subtitle.boundingBoxOfPath
let textWidth = max(wordBox.width, tagBox.width)
let groupWidth = bunnySize.width + gap + textWidth
let bunnyOrigin = CGPoint(x: (width - groupWidth) / 2, y: (height - bunnyHeight) / 2 - 6)
let textLeft = bunnyOrigin.x + bunnySize.width + gap
// Centre the lettering, from the tallest letter to the lowest descender, on the bunny's middle.
let textHeight = wordBox.height + taglineGap + tagBox.height
let wordBaseline = bunnyOrigin.y + bunnyHeight / 2 - textHeight / 2 - wordBox.minY
// The tagline then drops a further taglineDrop below that centred position.
let tagBaseline = wordBaseline + wordBox.maxY + taglineGap - tagBox.minY + taglineDrop

func placed(_ path: CGPath, x: CGFloat, baseline: CGFloat) -> String {
    var move = CGAffineTransform(translationX: x, y: baseline)
    return svgPath(path.copy(using: &move)!)
}

// Evenly spaced dots trace the take-off from the bottom edge to the bunny's hind feet. The arc
// leaves the ground steeply and meets the feet along the body's 40 degree line of flight.
let feet = CGPoint(x: bunnyOrigin.x + bunnySize.width * 0.05, y: bunnyOrigin.y + bunnyHeight * 0.95)
let flight = 40.0 * Double.pi / 180
let control = CGPoint(x: feet.x - 90 * cos(flight), y: feet.y + 90 * sin(flight))
let start = CGPoint(x: feet.x - 150, y: height + 20)
func arc(_ t: Double) -> CGPoint {
    CGPoint(x: (1 - t) * (1 - t) * start.x + 2 * (1 - t) * t * control.x + t * t * feet.x,
            y: (1 - t) * (1 - t) * start.y + 2 * (1 - t) * t * control.y + t * t * feet.y)
}
let samples = (0...400).map { arc(Double($0) / 400) }
var distance = [0.0]
for (a, b) in zip(samples, samples.dropFirst()) { distance.append(distance.last! + hypot(b.x - a.x, b.y - a.y)) }
var trail: [String] = []
for step in 0..<12 {
    let along = distance.last! - 34 - Double(step) * 26
    guard along > 0, let index = distance.firstIndex(where: { $0 >= along }) else { break }
    let dot = samples[index], radius = 7.0 - Double(step) * 0.45
    trail.append("<circle cx=\"\(number(dot.x))\" cy=\"\(number(dot.y))\" r=\"\(number(radius))\" fill-opacity=\"\(number(0.5 - Double(step) * 0.035))\"/>")
}

let svg = """
<svg xmlns="http://www.w3.org/2000/svg" width="\(Int(width))" height="\(Int(height))" viewBox="0 0 \(Int(width)) \(Int(height))">
  <title>bunnyhop · Google Play feature graphic</title>
  <defs>
    <linearGradient id="raspberry" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="\(Int(width))" y2="\(Int(height))">
      <stop stop-color="#ab2859"/>
      <stop offset="1" stop-color="#76163e"/>
    </linearGradient>
  </defs>
  <path fill="url(#raspberry)" d="M0 0h\(Int(width))v\(Int(height))H0z"/>
  <g id="trail" fill="\(cream)">
    \(trail.joined(separator: "\n    "))
  </g>
  <svg id="bunny" x="\(number(bunnyOrigin.x))" y="\(number(bunnyOrigin.y))" width="\(number(bunnySize.width))" height="\(number(bunnySize.height))" viewBox="\(number(bunnyUnits.minX)) \(number(bunnyUnits.minY)) \(number(bunnyUnits.width)) \(number(bunnyUnits.height))" overflow="visible">\(bunny)</svg>
  <path id="wordmark" fill="\(cream)" d="\(placed(wordmark, x: textLeft - wordBox.minX, baseline: wordBaseline))"/>
  <path id="tagline" fill="\(cream)" d="\(placed(subtitle, x: textLeft + textWidth - tagBox.maxX, baseline: tagBaseline))"/>
</svg>

"""
let svgURL = listing.appendingPathComponent("feature-graphic.svg")
try svg.write(to: svgURL, atomically: true, encoding: .utf8)

// Google Play takes a 24-bit PNG without alpha.
let rendered = temporary.appendingPathComponent("rendered.png")
try run("/usr/bin/env", ["rsvg-convert", "--width", String(Int(width)), "--height", String(Int(height)),
                         "--output", rendered.path, svgURL.path])
let picture = image(rendered)
let opaque = CGContext(data: nil, width: Int(width), height: Int(height), bitsPerComponent: 8, bytesPerRow: 0,
                       space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
opaque.draw(picture, in: CGRect(x: 0, y: 0, width: width, height: height))
let images = root.appendingPathComponent("fastlane/metadata/android/en-US/images")
try FileManager.default.createDirectory(at: images, withIntermediateDirectories: true)
let destination = CGImageDestinationCreateWithURL(images.appendingPathComponent("featureGraphic.png") as CFURL,
                                                  UTType.png.identifier as CFString, 1, nil)!
CGImageDestinationAddImage(destination, opaque.makeImage()!, nil)
guard CGImageDestinationFinalize(destination) else { fatalError("Could not write the feature graphic") }
