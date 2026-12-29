import Foundation
import Darwin

/// 一条 Python EdgeBridge 连接：按行收发 JSON，把每个请求丢到主线程的 BridgeWeb（隐藏 WKWebView）。
final class BridgeSession {
    private let fd: Int32
    private var readBuf = Data()
    private var closed = false
    private var web: BridgeWeb?
    private let writeLock = NSLock()

    init(fd: Int32) {
        self.fd = fd
    }

    func run() {
        DispatchQueue.main.async { self.web = BridgeWeb() }
        var buf = [UInt8](repeating: 0, count: 32768)
        while true {
            let n = recv(fd, &buf, buf.count, 0)
            if n <= 0 { break }
            readBuf.append(buf, count: n)
            while let idx = readBuf.firstIndex(of: 0x0A) {
                let line = readBuf.subdata(in: readBuf.startIndex..<idx)
                readBuf.removeSubrange(readBuf.startIndex...idx)
                if let obj = try? JSONSerialization.jsonObject(with: line) as? [String: Any] {
                    let op = obj["op"] as? String ?? ""
                    DispatchQueue.main.async {
                        self.web?.handle(req: obj, op: op) { [weak self] resp in
                            self?.writeJSON(resp)
                        }
                    }
                }
            }
        }
        closed = true
        DispatchQueue.main.async { self.web?.teardown() }
        close(fd)
        BridgeServer.shared.removeSession(self)
    }

    private func writeJSON(_ obj: [String: Any]) {
        if closed { return }
        guard JSONSerialization.isValidJSONObject(obj),
              let data = try? JSONSerialization.data(withJSONObject: obj, options: []) else { return }
        var payload = data
        payload.append(0x0A)
        writeLock.lock()
        defer { writeLock.unlock() }
        payload.withUnsafeBytes { (raw: UnsafeRawBufferPointer) in
            guard let base = raw.baseAddress else { return }
            var off = 0
            while off < raw.count {
                let r = Darwin.send(fd, base.advanced(by: off), raw.count - off, 0)
                if r <= 0 { break }
                off += r
            }
        }
    }

    func shutdown() {
        closed = true
        DispatchQueue.main.async { self.web?.teardown() }
        Darwin.shutdown(fd, SHUT_RDWR)
        close(fd)
    }
}