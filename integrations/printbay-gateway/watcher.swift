import AppKit
import Darwin
import Foundation

let home = FileManager.default.homeDirectoryForCurrentUser
let state = home.appendingPathComponent("Library/Application Support/Print Bay Gateway")
let downloads = home.appendingPathComponent("Downloads")
let fm = FileManager.default
let enabled = state.appendingPathComponent("downloads-approved")
let intake = state.appendingPathComponent("intake")
let seenFile = state.appendingPathComponent("intake-seen.json")
let statusFile = state.appendingPathComponent("watcher-status.json")
let extensions = Set(["stl", "obj", "3mf", "step", "stp", "fcstd", "gcode"])

func writeJSON(_ object: [String: String], to url: URL) {
    guard let data = try? JSONSerialization.data(withJSONObject: object) else { return }
    try? data.write(to: url, options: .atomic)
}

func signature(_ s: stat) -> String {
    "\(s.st_dev):\(s.st_ino):\(s.st_size):\(s.st_mtimespec.tv_sec):\(s.st_mtimespec.tv_nsec):\(s.st_ctimespec.tv_sec):\(s.st_ctimespec.tv_nsec)"
}

// The quarantine agent is a routing hint, not proof of sender identity.
func airDropHint(_ fd: Int32) -> Bool {
    let length = fgetxattr(fd, "com.apple.quarantine", nil, 0, 0, 0)
    guard length > 0 && length < 4096 else { return false }
    var bytes = [UInt8](repeating: 0, count: length)
    let read = fgetxattr(fd, "com.apple.quarantine", &bytes, length, 0, 0)
    guard read == length, let text = String(bytes: bytes, encoding: .utf8) else { return false }
    let fields = text.split(separator: ";", omittingEmptySubsequences: false)
    return fields.count >= 3 && ["sharingd", "airdrop"].contains(fields[2].lowercased())
}

func publish(_ url: URL, expected: String) -> Bool {
    let fd = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
    guard fd >= 0 else { return false }
    let input = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    var before = stat()
    guard fstat(fd, &before) == 0, (before.st_mode & S_IFMT) == S_IFREG,
          before.st_size > 0, before.st_size <= 50 * 1024 * 1024,
          signature(before) == expected, airDropHint(fd) else { return false }
    try? fm.createDirectory(at: intake, withIntermediateDirectories: true)
    let packet = intake.appendingPathComponent(".incoming-" + UUID().uuidString)
    let final = intake.appendingPathComponent(UUID().uuidString)
    do {
        try fm.createDirectory(at: packet, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: packet) }
        let target = packet.appendingPathComponent(url.lastPathComponent)
        guard fm.createFile(atPath: target.path, contents: nil,
                            attributes: [.posixPermissions: 0o600]) else { return false }
        let output = try FileHandle(forWritingTo: target)
        var remaining = Int(before.st_size)
        while remaining > 0 {
            let data = try input.read(upToCount: min(65536, remaining)) ?? Data()
            guard !data.isEmpty else { return false }
            try output.write(contentsOf: data)
            remaining -= data.count
        }
        try output.synchronize()
        try output.close()
        var after = stat()
        guard fstat(fd, &after) == 0, signature(after) == expected else { return false }
        try fm.moveItem(at: packet, to: final)
        return true
    } catch { return false }
}

final class Watcher {
    var stable: [String: (String, Date)] = [:]
    var seen: [String: String] = [:]
    var source: DispatchSourceFileSystemObject?
    var timer: DispatchSourceTimer?
    var fd: Int32 = -1
    var since: Double = 0
    let queue = DispatchQueue(label: "com.cdaprod.printbay-intake.scan")

    func scan() {
        guard fm.fileExists(atPath: enabled.path) else {
            writeJSON(["state": "downloads_permission_required"], to: statusFile)
            return
        }
        guard let configData = try? Data(contentsOf: state.appendingPathComponent("config.json")),
              let config = (try? JSONSerialization.jsonObject(with: configData)) as? [String: Any],
              let date = config["intake_since"] as? Double else { return }
        since = date
        if fd < 0 {
            fd = open(downloads.path, O_EVTONLY)
            if fd >= 0 {
                let event = DispatchSource.makeFileSystemObjectSource(
                    fileDescriptor: fd, eventMask: [.write, .rename, .delete], queue: queue)
                event.setEventHandler { [weak self] in self?.scan() }
                event.resume()
                source = event
            }
        }
        guard let files = try? fm.contentsOfDirectory(at: downloads, includingPropertiesForKeys: nil)
        else {
            writeJSON(["state": "downloads_access_denied"], to: statusFile)
            return
        }
        writeJSON(["state": "watching"], to: statusFile)
        for url in files where extensions.contains(url.pathExtension.lowercased()) {
            var info = stat()
            guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
                  Double(info.st_ctimespec.tv_sec) >= since else { continue }
            let sig = signature(info)
            let key = url.path
            if seen[key] == sig { continue }
            if stable[key]?.0 != sig { stable[key] = (sig, Date()); continue }
            guard let first = stable[key], Date().timeIntervalSince(first.1) >= 3 else { continue }
            let handle = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
            guard handle >= 0 else { continue }
            let hint = airDropHint(handle)
            close(handle)
            if !hint || publish(url, expected: sig) {
                seen[key] = sig
                writeJSON(seen, to: seenFile)
            }
            stable.removeValue(forKey: key)
        }
    }

    func start() {
        if let data = try? Data(contentsOf: seenFile),
           let saved = (try? JSONSerialization.jsonObject(with: data)) as? [String: String] {
            seen = saved
        }
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now(), repeating: .seconds(3))
        timer.setEventHandler { [weak self] in self?.scan() }
        timer.resume()
        self.timer = timer
        dispatchMain()
    }
}

if CommandLine.arguments.contains("--watch") {
    umask(0o077)
    let watcher = Watcher()
    watcher.start()
} else {
    let app = NSApplication.shared
    app.setActivationPolicy(.regular)
    app.activate(ignoringOtherApps: true)
    let alert = NSAlert()
    alert.messageText = "Enable Print Bay AirDrop intake"
    alert.informativeText = "Allow this app to read Downloads so it can detect new AirDrop files. Other downloads are ignored. macOS may ask for permission."
    alert.addButton(withTitle: "Enable Downloads Access")
    alert.addButton(withTitle: "Cancel")
    if alert.runModal() == .alertFirstButtonReturn {
        do {
            _ = try fm.contentsOfDirectory(at: downloads, includingPropertiesForKeys: nil)
            try Data().write(to: enabled, options: .atomic)
            let done = NSAlert()
            done.messageText = "Print Bay intake enabled"
            done.informativeText = "The background gateway will watch for new AirDrop files."
            done.runModal()
        } catch {
            let failure = NSAlert()
            failure.messageText = "Downloads access was denied"
            failure.informativeText = "Enable Print Bay Intake in System Settings → Privacy & Security → Files and Folders, then open this app again."
            failure.runModal()
        }
    }
    app.terminate(nil)
}
