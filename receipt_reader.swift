// Read one receipt from stdin with the local macOS frameworks. Never open URLs.
import Foundation
import PDFKit
import Vision

func recognize(_ image: CGImage) throws -> String {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US"]
    try VNImageRequestHandler(cgImage: image).perform([request])
    return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        .joined(separator: "\n")
}

struct Page: Encodable {
    let text: String
    let more: Bool

    init(_ text: String?, more: Bool = false) {
        let value = text ?? ""
        self.text = value.utf8.count <= 65536 ? value : ""
        self.more = more
    }
}

func read(_ data: Data, number: Int) throws -> Page? {
    if data.starts(with: "%PDF-".utf8) {
        guard let doc = PDFDocument(data: data), !doc.isLocked, number <= doc.pageCount,
              let page = doc.page(at: number - 1) else { return nil }
        let more = number < doc.pageCount
        if let text = page.string, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return Page(text, more: more)
        }
        let preview = page.thumbnail(of: NSSize(width: 2200, height: 2200), for: .mediaBox)
        let image = preview.cgImage(forProposedRect: nil, context: nil, hints: nil)
        return Page(image.flatMap { try? recognize($0) }, more: more)
    }
    guard number == 1, let source = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
    let options: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceThumbnailMaxPixelSize: 2400
    ]
    guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else { return nil }
    return Page(try recognize(image))
}

if let arg = CommandLine.arguments.dropFirst().first, let number = Int(arg), number > 0,
   let result = try? read(FileHandle.standardInput.readDataToEndOfFile(), number: number),
   let data = try? JSONEncoder().encode(result) {
    FileHandle.standardOutput.write(data)
}
