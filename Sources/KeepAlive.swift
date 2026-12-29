import Foundation
import AVFoundation
import UIKit

/// iOS 端「保活」：播放 0 音量音频（配合 UIBackgroundModes: audio）让 App 在后台/息屏后仍保持运行，
/// 对应安卓模块的守护进程 + 前台服务 + 唤醒锁。
final class KeepAliveManager {
    static let shared = KeepAliveManager()

    private var player: AVAudioPlayer?
    private(set) var active = false

    private init() {}

    func start() {
        if active { return }
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.playback, options: [.mixWithOthers])
            try session.setActive(true)
        } catch {
            // 音频会话失败也继续尝试播放
        }
        guard let data = Self.silentWav(seconds: 2) else { return }
        do {
            let p = try AVAudioPlayer(data: data)
            p.numberOfLoops = -1
            p.volume = 0.0
            p.prepareToPlay()
            p.play()
            player = p
            active = true
            UIApplication.shared.isIdleTimerDisabled = true
        } catch {
            active = false
        }
    }

    func stop() {
        player?.stop()
        player = nil
        active = false
        UIApplication.shared.isIdleTimerDisabled = false
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    /// 生成一段全零的 8kHz/8bit 单声道 WAV。
    static func silentWav(seconds: Int) -> Data? {
        let sampleRate: UInt32 = 8000
        let channels: UInt16 = 1
        let bits: UInt16 = 8
        let dataSize = Int(sampleRate) * max(1, seconds)
        let byteRate = sampleRate * UInt32(channels) * UInt32(bits / 8)
        let blockAlign = channels * (bits / 8)
        var d = Data()
        func putStr(_ s: String) { d.append(contentsOf: Array(s.utf8)) }
        func put32(_ v: UInt32) { var x = v.littleEndian; withUnsafeBytes(of: &x) { d.append(contentsOf: $0) } }
        func put16(_ v: UInt16) { var x = v.littleEndian; withUnsafeBytes(of: &x) { d.append(contentsOf: $0) } }
        putStr("RIFF")
        put32(UInt32(36 + dataSize))
        putStr("WAVE")
        putStr("fmt ")
        put32(16)
        put16(1)
        put16(channels)
        put32(sampleRate)
        put32(byteRate)
        put16(blockAlign)
        put16(bits)
        putStr("data")
        put32(UInt32(dataSize))
        d.append(Data(count: dataSize))
        return d
    }
}