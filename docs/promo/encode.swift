// Encode numbered JPEG/PNG frames into an H.264 MP4 with AVFoundation (macOS, no ffmpeg needed),
// optionally with a soundtrack cut in at a given second, faded in and out, as 128 kbps AAC.
// Usage: swift docs/promo/encode.swift <frames-dir> <out.mp4> [fps=30] [bitrate=2500000] [audio-file] [audio-start-seconds=0]
import AVFoundation
import CoreGraphics
import Foundation
import ImageIO

let args = CommandLine.arguments
guard args.count >= 3 else {
    print("usage: swift encode.swift <frames-dir> <out.mp4> [fps] [bitrate] [audio-file] [audio-start-seconds]")
    exit(1)
}
let dir = URL(fileURLWithPath: args[1])
let outURL = URL(fileURLWithPath: args[2])
let fps = Int32(args.count > 3 ? Int(args[3])! : 30)
let bitrate = args.count > 4 ? Int(args[4])! : 2_500_000
let audioPath = args.count > 5 ? args[5] : nil
let audioStart = args.count > 6 ? Double(args[6])! : 0
let fadeIn = 0.6, fadeOut = 1.2

let files = try FileManager.default.contentsOfDirectory(atPath: dir.path)
    .filter { $0.hasSuffix(".jpg") || $0.hasSuffix(".png") }.sorted()
guard let first = files.first,
      let src0 = CGImageSourceCreateWithURL(dir.appendingPathComponent(first) as CFURL, nil),
      let img0 = CGImageSourceCreateImageAtIndex(src0, 0, nil) else {
    print("no frames in \(dir.path)")
    exit(1)
}
let width = img0.width, height = img0.height
let duration = CMTime(value: CMTimeValue(files.count), timescale: fps)
try? FileManager.default.removeItem(at: outURL)

let writer = try AVAssetWriter(outputURL: outURL, fileType: .mp4)
let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
    AVVideoCodecKey: AVVideoCodecType.h264,
    AVVideoWidthKey: width,
    AVVideoHeightKey: height,
    AVVideoCompressionPropertiesKey: [
        AVVideoAverageBitRateKey: bitrate,
        AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel,
        AVVideoMaxKeyFrameIntervalKey: Int(fps) * 2,
    ],
])
input.expectsMediaDataInRealTime = false
let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: [
    kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
    kCVPixelBufferWidthKey as String: width,
    kCVPixelBufferHeightKey as String: height,
])
writer.add(input)

// Soundtrack: read the stretch [audioStart, audioStart + video length] through a volume ramp, as 16-bit PCM.
var audio: (input: AVAssetWriterInput, reader: AVAssetReader, output: AVAssetReaderAudioMixOutput)?
if let audioPath {
    let asset = AVURLAsset(url: URL(fileURLWithPath: audioPath))
    guard let track = asset.tracks(withMediaType: .audio).first else {
        print("no audio track in \(audioPath)")
        exit(1)
    }
    let start = CMTime(seconds: audioStart, preferredTimescale: 48000)
    let reader = try AVAssetReader(asset: asset)
    reader.timeRange = CMTimeRange(start: start, duration: duration)
    let output = AVAssetReaderAudioMixOutput(audioTracks: [track], audioSettings: [
        AVFormatIDKey: kAudioFormatLinearPCM, AVLinearPCMBitDepthKey: 16, AVLinearPCMIsFloatKey: false,
        AVLinearPCMIsBigEndianKey: false, AVLinearPCMIsNonInterleaved: false,
        AVSampleRateKey: 48000, AVNumberOfChannelsKey: 2,
    ])
    let ramp = AVMutableAudioMixInputParameters(track: track)
    let seconds = { (s: Double) in CMTime(seconds: s, preferredTimescale: 48000) }
    ramp.setVolumeRamp(fromStartVolume: 0, toEndVolume: 1, timeRange: CMTimeRange(start: start, duration: seconds(fadeIn)))
    ramp.setVolumeRamp(fromStartVolume: 1, toEndVolume: 0,
                       timeRange: CMTimeRange(start: start + duration - seconds(fadeOut), duration: seconds(fadeOut)))
    let mix = AVMutableAudioMix()
    mix.inputParameters = [ramp]
    output.audioMix = mix
    reader.add(output)
    let audioInput = AVAssetWriterInput(mediaType: .audio, outputSettings: [
        AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 48000, AVNumberOfChannelsKey: 2, AVEncoderBitRateKey: 128_000,
    ])
    audioInput.expectsMediaDataInRealTime = false
    writer.add(audioInput)
    audio = (audioInput, reader, output)
}

// Audio samples keep their time in the source track; move them so the cut-in point plays at 0.
func shifted(_ buffer: CMSampleBuffer, by offset: CMTime) -> CMSampleBuffer? {
    var count: CMItemCount = 0
    CMSampleBufferGetSampleTimingInfoArray(buffer, entryCount: 0, arrayToFill: nil, entriesNeededOut: &count)
    var timing = [CMSampleTimingInfo](repeating: CMSampleTimingInfo(), count: count)
    CMSampleBufferGetSampleTimingInfoArray(buffer, entryCount: count, arrayToFill: &timing, entriesNeededOut: &count)
    for k in 0..<count {
        timing[k].presentationTimeStamp = timing[k].presentationTimeStamp - offset
        timing[k].decodeTimeStamp = .invalid
    }
    var out: CMSampleBuffer?
    CMSampleBufferCreateCopyWithNewTiming(allocator: nil, sampleBuffer: buffer, sampleTimingEntryCount: count,
                                          sampleTimingArray: &timing, sampleBufferOut: &out)
    return out
}

writer.startWriting()
writer.startSession(atSourceTime: .zero)
let done = DispatchGroup()

// The writer interleaves the tracks, so each one is fed from its own queue whenever it has room.
var next = 0
done.enter()
input.requestMediaDataWhenReady(on: DispatchQueue(label: "video")) {
    while input.isReadyForMoreMediaData {
        guard next < files.count else {
            input.markAsFinished()
            done.leave()
            return
        }
        let name = files[next]
        if let src = CGImageSourceCreateWithURL(dir.appendingPathComponent(name) as CFURL, nil),
           let image = CGImageSourceCreateImageAtIndex(src, 0, nil) {
            var buffer: CVPixelBuffer?
            CVPixelBufferPoolCreatePixelBuffer(nil, adaptor.pixelBufferPool!, &buffer)
            if let pb = buffer {
                CVPixelBufferLockBaseAddress(pb, [])
                let ctx = CGContext(data: CVPixelBufferGetBaseAddress(pb), width: width, height: height, bitsPerComponent: 8,
                                    bytesPerRow: CVPixelBufferGetBytesPerRow(pb), space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                    bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)!
                ctx.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
                CVPixelBufferUnlockBaseAddress(pb, [])
                adaptor.append(pb, withPresentationTime: CMTime(value: CMTimeValue(next), timescale: fps))
            }
        }
        if next % 300 == 0 { print("encoded \(next) / \(files.count)") }
        next += 1
    }
}

if let audio {
    let offset = CMTime(seconds: audioStart, preferredTimescale: 48000)
    audio.reader.startReading()
    var finished = false
    done.enter()
    audio.input.requestMediaDataWhenReady(on: DispatchQueue(label: "audio")) {
        while audio.input.isReadyForMoreMediaData && !finished {
            guard let buffer = audio.output.copyNextSampleBuffer() else {
                finished = true
                audio.input.markAsFinished()
                done.leave()
                return
            }
            if let moved = shifted(buffer, by: offset) { audio.input.append(moved) }
        }
    }
}

done.wait()
let closed = DispatchSemaphore(value: 0)
writer.finishWriting { closed.signal() }
closed.wait()
if writer.status != .completed {
    print("failed: \(writer.error?.localizedDescription ?? "unknown")")
    exit(1)
}
let sound = audioPath.map { " · audio from \(URL(fileURLWithPath: $0).lastPathComponent) at \(audioStart) s" } ?? ""
print("wrote \(outURL.path) · \(files.count) frames · \(width)x\(height) @ \(fps) fps\(sound)")
