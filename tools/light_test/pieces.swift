// Copies pieces of a long sample file as raw 32-bit floats, the left channel and then the right one, for render.py.
//   swift pieces.swift <file> <folder>     with a line "<first frame> <frames> <name>" on stdin for each piece
import AVFoundation

let given = CommandLine.arguments
let file = try AVAudioFile(forReading: URL(fileURLWithPath: given[1]), commonFormat: .pcmFormatFloat32, interleaved: false)
while let line = readLine() {
  let words = line.split(separator: " ")
  file.framePosition = AVAudioFramePosition(words[0])!
  let piece = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: AVAudioFrameCount(words[1])!)!
  try file.read(into: piece, frameCount: piece.frameCapacity)
  var data = Data()
  for side in 0..<2 {
    let channel = min(side, Int(file.processingFormat.channelCount) - 1)
    data.append(UnsafeBufferPointer(start: piece.floatChannelData![channel], count: Int(piece.frameLength)))
  }
  try data.write(to: URL(fileURLWithPath: given[2] + "/" + words[2] + ".f32"))
}
