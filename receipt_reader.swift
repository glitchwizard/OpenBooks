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

func read(_ data: Data) throws -> String? {
    if data.starts(with: "%PDF-".utf8) {
        guard let doc = PDFDocument(data: data), !doc.isLocked, doc.pageCount == 1,
              let page = doc.page(at: 0) else { return nil }
        if let text = page.string, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return text
        }
        let preview = page.thumbnail(of: NSSize(width: 2200, height: 2200), for: .mediaBox)
        guard let image = preview.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return nil }
        return try recognize(image)
    }
    guard let source = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
    let options: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceThumbnailMaxPixelSize: 2400
    ]
    guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else { return nil }
    return try recognize(image)
}

if let text = try? read(FileHandle.standardInput.readDataToEndOfFile()), text.utf8.count <= 65536 {
    print(text, terminator: "")
}
