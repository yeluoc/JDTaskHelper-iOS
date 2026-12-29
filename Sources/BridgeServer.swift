import Foundation
import Darwin

/// 听 127.0.0.1:JD_BRIDGE_PORT 的 JSON 行协议服务（对应安卓端 App 的 JD_BRIDGE_PORT 签名桥端口）。
final class BridgeServer {
    static let shared = BridgeServer()

    private(set) var port: UInt16 = 0
    private var listenFD: Int32 = -1
    private var running = false
    private let lock = NSLock()
    private var sessions: [ObjectIdentifier: BridgeSession] = [:]

    private init() {}

    func start() -> UInt16 {
        stop()
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        if fd < 0 { return 0 }
        var one: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, socklen_t(MemoryLayout<Int32>.size))
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
        let brc = withUnsafePointer(to: &addr) { ptr -> Int32 in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                bind(fd, sa, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        if brc != 0 || listen(fd, 16) != 0 {
            close(fd)
            return 0
        }
        var bound = sockaddr_in()
        var blen = socklen_t(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafeMutablePointer(to: &bound) { ptr -> Int32 in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                getsockname(fd, sa, &blen)
            }
        }
        let p = UInt16(bigEndian: bound.sin_port)
        listenFD = fd
        port = p
        running = true
        let t = Thread { [weak self] in self?.acceptLoop() }
        t.name = "jd.bridge.accept"
        t.start()
        return p
    }

    func stop() {
        running = false
        if listenFD >= 0 {
            close(listenFD)
            listenFD = -1
        }
        lock.lock()
        let all = Array(sessions.values)
        sessions.removeAll()
        lock.unlock()
        for s in all { s.shutdown() }
        port = 0
    }

    private func acceptLoop() {
        while running && listenFD >= 0 {
            var caddr = sockaddr_in()
            var clen = socklen_t(MemoryLayout<sockaddr_in>.size)
            let cfd = withUnsafeMutablePointer(to: &caddr) { ptr -> Int32 in
                ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                    accept(listenFD, sa, &clen)
                }
            }
            if cfd < 0 {
                if !running { break }
                usleep(30000)
                continue
            }
            var one: Int32 = 1
            setsockopt(cfd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size))
            let session = BridgeSession(fd: cfd)
            lock.lock()
            sessions[ObjectIdentifier(session)] = session
            lock.unlock()
            Thread.detachNewThread { session.run() }
        }
    }

    func removeSession(_ s: BridgeSession) {
        lock.lock()
        sessions.removeValue(forKey: ObjectIdentifier(s))
        lock.unlock()
    }

    var sessionCount: Int {
        lock.lock()
        defer { lock.unlock() }
        return sessions.count
    }
}