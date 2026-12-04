// StemTube Desktop — macOS shell: control window, engine download, engine lifetime.
//
// The macOS counterpart of the Windows Tauri shell (src-tauri/src/main.rs) and
// of the Linux .deb launcher (linux-installer/deb/stemtube-run.sh). There is no
// embedded webview: StemTube runs in the user's default browser. This small
// native app owns everything around it:
//
//   1. On first launch it downloads the self-contained engine for this Mac
//      (Intel or Apple Silicon) — Python, every dependency, ffmpeg, the app
//      code — checks its sha256 and unpacks it into
//      ~/Library/Application Support/StemTube Desktop/engine.
//   2. On every launch it reads update/engine-macos.json: when a newer engine
//      GENERATION is published (a change of the Python environment, which the
//      in-app updater cannot deliver), it replaces the engine. The library,
//      database and settings live in .../StemTube Desktop/data and are never
//      touched. File-level updates are the engine's own business
//      (core/updater.py, update/manifest-macos.json); this window only shows
//      their progress.
//   3. It starts the engine (engine/run.sh), waits for the web server on
//      127.0.0.1:5011, opens the browser, and stays on screen as the control
//      window: reopen the page, quit. Closing it stops the engine.
//
// Built by macos-installer/build-app.sh (swiftc, universal binary, no Xcode
// project). AppKit only, no third-party code.

import Cocoa
import CryptoKit

// MARK: - Configuration

enum Config {
    static let appName = "StemTube Desktop"
    static let port: UInt16 = 5011
    static let startupTimeout: TimeInterval = 300

    /// An installed engine older than this is replaced even when the index
    /// cannot be read. Bump together with ENGINE_GENERATION in build-engine.sh
    /// when a new shell REQUIRES the new engine.
    static let minEngineGeneration = 1

    /// Where the engines are published. A small JSON file in the app's own
    /// repository, so that publishing an engine never needs a new shell.
    static let indexURL = "https://raw.githubusercontent.com/benasterisk/stemtube-desktop-app/macos-variant/update/engine-macos.json"

    /// Used only when the index cannot be read and no engine is installed.
    static let fallbackBase = "https://github.com/benasterisk/stemtube-desktop-releases/releases/latest/download"

    static let env = ProcessInfo.processInfo.environment

    /// Everything the app writes. STEMTUBE_SUPPORT_DIR relocates it (tests).
    static let supportDir: URL = {
        if let custom = env["STEMTUBE_SUPPORT_DIR"], !custom.isEmpty {
            return URL(fileURLWithPath: custom, isDirectory: true)
        }
        return FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent(appName, isDirectory: true)
    }()
    static let engineDir = supportDir.appendingPathComponent("engine", isDirectory: true)
    static let dataDir = supportDir.appendingPathComponent("data", isDirectory: true)
    static let downloadDir = supportDir.appendingPathComponent("download", isDirectory: true)
    static let logsDir: URL = {
        if let custom = env["STEMTUBE_SUPPORT_DIR"], !custom.isEmpty {
            return URL(fileURLWithPath: custom, isDirectory: true).appendingPathComponent("logs", isDirectory: true)
        }
        return FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Logs/\(appName)", isDirectory: true)
    }()

    static var appURL: URL { URL(string: "http://127.0.0.1:\(port)")! }
    static var shellVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0"
    }
}

struct ShellError: Error {
    let message: String
    init(_ message: String) { self.message = message }
}

func describe(_ error: Error) -> String {
    (error as? ShellError)?.message ?? error.localizedDescription
}

// MARK: - Log

enum Log {
    private static let queue = DispatchQueue(label: "stemtube.log")
    private static let stamp: ISO8601DateFormatter = ISO8601DateFormatter()

    static func write(_ message: String) {
        let line = "[\(stamp.string(from: Date()))] \(message)\n"
        queue.async {
            let fm = FileManager.default
            try? fm.createDirectory(at: Config.logsDir, withIntermediateDirectories: true)
            let file = Config.logsDir.appendingPathComponent("shell.log")
            if let handle = try? FileHandle(forWritingTo: file) {
                handle.seekToEndOfFile()
                handle.write(line.data(using: .utf8)!)
                try? handle.close()
            } else {
                try? line.data(using: .utf8)!.write(to: file)
            }
        }
        FileHandle.standardError.write(line.data(using: .utf8)!)
    }
}

// MARK: - Small system helpers

/// The Mac's real architecture, even when this process runs under Rosetta.
func hardwareArch() -> String {
    var value: Int32 = 0
    var size = MemoryLayout<Int32>.size
    if sysctlbyname("hw.optional.arm64", &value, &size, nil, 0) == 0, value == 1 {
        return "arm64"
    }
    return "x86_64"
}

func macOSVersionString() -> String {
    let v = ProcessInfo.processInfo.operatingSystemVersion
    return "\(v.majorVersion).\(v.minorVersion)"
}

/// "13.0" <= this Mac's version?
func macOSIsAtLeast(_ wanted: String) -> Bool {
    let parts = wanted.split(separator: ".").compactMap { Int($0) }
    guard let major = parts.first else { return true }
    let version = OperatingSystemVersion(majorVersion: major,
                                         minorVersion: parts.count > 1 ? parts[1] : 0,
                                         patchVersion: 0)
    return ProcessInfo.processInfo.isOperatingSystemAtLeast(version)
}

func megabytes(_ bytes: Int64) -> String {
    bytes >= 1_000_000_000
        ? String(format: "%.2f GB", Double(bytes) / 1_000_000_000)
        : "\(bytes / 1_000_000) MB"
}

func fileSize(_ url: URL) -> Int64 {
    ((try? FileManager.default.attributesOfItem(atPath: url.path))?[.size] as? NSNumber)?.int64Value ?? 0
}

/// Is something accepting connections on the app's port?
func portIsOpen() -> Bool {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    guard fd >= 0 else { return false }
    defer { _ = Darwin.close(fd) }
    var addr = sockaddr_in()
    addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    addr.sin_family = sa_family_t(AF_INET)
    addr.sin_port = Config.port.bigEndian
    addr.sin_addr.s_addr = inet_addr("127.0.0.1")
    return withUnsafePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
        }
    }
}

@discardableResult
func run(_ tool: String, _ arguments: [String]) -> Int32 {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: tool)
    process.arguments = arguments
    process.standardOutput = FileHandle.nullDevice
    process.standardError = FileHandle.nullDevice
    do { try process.run() } catch { return -1 }
    process.waitUntilExit()
    return process.terminationStatus
}

// MARK: - Engine: what is installed, what is published

struct InstalledEngine {
    let generation: Int
    let arch: String
    let commit: String
    let version: String
}

/// The engine on disk, or nil when there is none or it is incomplete.
func installedEngine() -> InstalledEngine? {
    let fm = FileManager.default
    let dir = Config.engineDir
    guard fm.isExecutableFile(atPath: dir.appendingPathComponent("python/bin/python3").path),
          fm.fileExists(atPath: dir.appendingPathComponent("app/app.py").path),
          fm.fileExists(atPath: dir.appendingPathComponent("run.sh").path),
          let data = try? Data(contentsOf: dir.appendingPathComponent("stemtube-engine.json")),
          let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    else { return nil }
    return InstalledEngine(generation: json["generation"] as? Int ?? 1,
                           arch: json["arch"] as? String ?? "",
                           commit: json["commit"] as? String ?? "?",
                           version: json["version"] as? String ?? "?")
}

struct EngineSource {
    let url: URL
    var sha256: String?
    let size: Int64?
    let minMacOS: String?
}

struct EngineIndex {
    let generation: Int
    let sources: [String: EngineSource]
    let appVersion: String?
    let appURL: URL?
}

func fetch(_ url: URL, timeout: TimeInterval) -> Data? {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.timeoutIntervalForRequest = timeout
    configuration.timeoutIntervalForResource = timeout
    configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
    let session = URLSession(configuration: configuration)
    defer { session.finishTasksAndInvalidate() }
    let done = DispatchSemaphore(value: 0)
    var result: Data?
    session.dataTask(with: url) { data, response, _ in
        if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            result = nil
        } else {
            result = data
        }
        done.signal()
    }.resume()
    done.wait()
    return result
}

/// update/engine-macos.json, or nil when offline / unreadable.
func fetchIndex() -> EngineIndex? {
    let address = Config.env["STEMTUBE_ENGINE_INDEX_URL"] ?? Config.indexURL
    guard let url = URL(string: address),
          let data = fetch(url, timeout: 8),
          let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
          let generation = json["generation"] as? Int
    else { return nil }
    var sources: [String: EngineSource] = [:]
    for (arch, value) in (json["engines"] as? [String: Any] ?? [:]) {
        guard let entry = value as? [String: Any],
              let address = entry["url"] as? String, let url = URL(string: address) else { continue }
        sources[arch] = EngineSource(url: url,
                                     sha256: (entry["sha256"] as? String)?.lowercased(),
                                     size: (entry["size"] as? NSNumber)?.int64Value,
                                     minMacOS: entry["min_macos"] as? String)
    }
    let app = json["app"] as? [String: Any]
    return EngineIndex(generation: generation, sources: sources,
                       appVersion: app?["version"] as? String,
                       appURL: (app?["url"] as? String).flatMap { URL(string: $0) })
}

// MARK: - Download, verify, unpack

final class Downloader: NSObject, URLSessionDownloadDelegate {
    private let destination: URL
    private let done = DispatchSemaphore(value: 0)
    private var failure: Error?
    private var resumeData: Data?
    private var finished = false
    var onProgress: ((Int64, Int64) -> Void)?

    init(destination: URL) { self.destination = destination }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                    didWriteData bytesWritten: Int64, totalBytesWritten: Int64,
                    totalBytesExpectedToWrite: Int64) {
        onProgress?(totalBytesWritten, totalBytesExpectedToWrite)
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                    didFinishDownloadingTo location: URL) {
        if let http = downloadTask.response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            failure = ShellError("The download server answered with an error (HTTP \(http.statusCode)).")
            return
        }
        do {
            try? FileManager.default.removeItem(at: destination)
            try FileManager.default.moveItem(at: location, to: destination)
            finished = true
        } catch {
            failure = error
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        if let error = error {
            failure = error
            resumeData = (error as NSError).userInfo[NSURLSessionDownloadTaskResumeData] as? Data
        }
        done.signal()
    }

    /// Blocks until the file is at `destination`. A dropped connection is
    /// resumed where it stopped, a few times, before giving up.
    func download(_ url: URL) throws {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 60
        configuration.waitsForConnectivity = false
        let session = URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        for attempt in 1...6 {
            failure = nil
            let task = resumeData.map { session.downloadTask(withResumeData: $0) }
                ?? session.downloadTask(with: url)
            resumeData = nil
            task.resume()
            done.wait()
            if finished { return }
            Log.write("download attempt \(attempt) failed: \(failure.map(describe) ?? "?")")
            if failure is ShellError { break }      // an HTTP error will not heal
            Thread.sleep(forTimeInterval: 3)
        }
        throw ShellError("The download did not complete (\(failure.map(describe) ?? "unknown error")). Check your internet connection, then try again.")
    }
}

func sha256(of file: URL, progress: (Double) -> Void) throws -> String {
    let handle = try FileHandle(forReadingFrom: file)
    defer { try? handle.close() }
    let total = max(fileSize(file), 1)
    var hasher = SHA256()
    var read: Int64 = 0
    while true {
        let chunk: Data = autoreleasepool { handle.readData(ofLength: 4 << 20) }
        if chunk.isEmpty { break }
        hasher.update(data: chunk)
        read += Int64(chunk.count)
        progress(Double(read) / Double(total))
    }
    return hasher.finalize().map { String(format: "%02x", $0) }.joined()
}

/// Unpack a .tar.gz / .tar.xz with the system tar. The archive is fed through
/// a pipe so that progress is exact (bytes consumed / archive size).
func unpack(_ archive: URL, into directory: URL, progress: (Double) -> Void) throws {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/usr/bin/tar")
    process.arguments = ["-xf", "-", "-C", directory.path]
    let input = Pipe()
    let errors = Pipe()
    process.standardInput = input
    process.standardOutput = FileHandle.nullDevice
    process.standardError = errors
    var errorText = Data()
    let errorLock = NSLock()
    errors.fileHandleForReading.readabilityHandler = { handle in
        let data = handle.availableData
        errorLock.lock(); errorText.append(data); errorLock.unlock()
    }
    try process.run()

    let source = try FileHandle(forReadingFrom: archive)
    defer { try? source.close() }
    let total = max(fileSize(archive), 1)
    var fed: Int64 = 0
    let writer = input.fileHandleForWriting
    var feedError: Error?
    while true {
        let chunk: Data = autoreleasepool { source.readData(ofLength: 1 << 20) }
        if chunk.isEmpty { break }
        do { try writer.write(contentsOf: chunk) } catch { feedError = error; break }
        fed += Int64(chunk.count)
        progress(Double(fed) / Double(total))
    }
    try? writer.close()
    process.waitUntilExit()
    errors.fileHandleForReading.readabilityHandler = nil
    if process.terminationStatus != 0 || feedError != nil {
        errorLock.lock()
        let text = String(data: errorText.suffix(400), encoding: .utf8) ?? ""
        errorLock.unlock()
        Log.write("tar failed (\(process.terminationStatus)): \(text)")
        throw ShellError("The engine could not be unpacked. Check the free space on your disk, then try again.")
    }
}

// MARK: - Engine process

final class EngineProcess {
    private(set) var pid: pid_t = 0
    private var watcher: DispatchSourceProcess?
    private let lock = NSLock()
    private var exited = false
    var onExit: ((Int32) -> Void)?

    var hasExited: Bool { lock.lock(); defer { lock.unlock() }; return exited }
    var isRunning: Bool { pid > 0 && !hasExited }

    static var logFile: URL { Config.logsDir.appendingPathComponent("engine.log") }

    /// Stop engine processes left behind by a session that did not end
    /// cleanly (crash, force quit): they would still hold the port and serve
    /// the old code. Matches every process started from the engine's Python.
    static func stopStrays() {
        let python = Config.engineDir.appendingPathComponent("python/bin/python").path
        let pattern = NSRegularExpression.escapedPattern(for: python)
        if run("/usr/bin/pkill", ["-f", pattern]) == 0 {
            Log.write("stopped engine process(es) left from an earlier session")
            Thread.sleep(forTimeInterval: 1.5)
            run("/usr/bin/pkill", ["-9", "-f", pattern])
            Thread.sleep(forTimeInterval: 0.3)
        }
    }

    func start() throws {
        let fm = FileManager.default
        try fm.createDirectory(at: Config.logsDir, withIntermediateDirectories: true)
        try fm.createDirectory(at: Config.dataDir, withIntermediateDirectories: true)
        // Keep the previous session's log: it is the one that explains a crash.
        let log = EngineProcess.logFile
        if fileSize(log) > 0 {
            let previous = log.appendingPathExtension("1")
            try? fm.removeItem(at: previous)
            try? fm.moveItem(at: log, to: previous)
        }

        var environment = Config.env
        environment["STEMTUBE_DATA_DIR"] = Config.dataDir.path
        environment["STEMTUBE_SHELL"] = "macos-app \(Config.shellVersion)"

        var attributes: posix_spawnattr_t?
        posix_spawnattr_init(&attributes)
        defer { posix_spawnattr_destroy(&attributes) }
        // Own process group: quitting signals the engine AND what it started
        // (a Demucs separation is a child process).
        // Default signal handling: this app ignores SIGTERM/SIGINT/SIGHUP (it
        // handles them through dispatch sources) and SIGPIPE, and an ignored
        // signal stays ignored across exec — the engine would not hear "stop".
        var defaults = sigset_t()
        sigemptyset(&defaults)
        for number in [SIGTERM, SIGINT, SIGHUP, SIGPIPE] { sigaddset(&defaults, number) }
        posix_spawnattr_setsigdefault(&attributes, &defaults)
        var mask = sigset_t()
        sigemptyset(&mask)
        posix_spawnattr_setsigmask(&attributes, &mask)
        posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_CLOEXEC_DEFAULT
                                                    | POSIX_SPAWN_SETSIGDEF | POSIX_SPAWN_SETSIGMASK))
        posix_spawnattr_setpgroup(&attributes, 0)

        var actions: posix_spawn_file_actions_t?
        posix_spawn_file_actions_init(&actions)
        defer { posix_spawn_file_actions_destroy(&actions) }
        posix_spawn_file_actions_addopen(&actions, 0, "/dev/null", O_RDONLY, 0)
        posix_spawn_file_actions_addopen(&actions, 1, log.path, O_WRONLY | O_CREAT | O_APPEND, 0o644)
        posix_spawn_file_actions_adddup2(&actions, 1, 2)

        let arguments = ["/bin/bash", Config.engineDir.appendingPathComponent("run.sh").path]
        var argv: [UnsafeMutablePointer<CChar>?] = arguments.map { strdup($0) } + [nil]
        var envp: [UnsafeMutablePointer<CChar>?] = environment.map { strdup("\($0.key)=\($0.value)") } + [nil]
        defer {
            argv.forEach { free($0) }
            envp.forEach { free($0) }
        }
        var child: pid_t = 0
        let status = posix_spawn(&child, "/bin/bash", &actions, &attributes, &argv, &envp)
        guard status == 0 else {
            throw ShellError("The engine could not be started (\(String(cString: strerror(status)))).")
        }
        pid = child
        Log.write("engine started, pid \(child)")

        let source = DispatchSource.makeProcessSource(identifier: child, eventMask: .exit, queue: .global())
        source.setEventHandler { [weak self] in
            var raw: Int32 = 0
            waitpid(child, &raw, 0)
            let code = (raw & 0x7f) == 0 ? (raw >> 8) & 0xff : -(raw & 0x7f)   // exit code, or -signal
            Log.write("engine exited (\(code))")
            guard let self = self else { return }
            self.lock.lock(); self.exited = true; self.lock.unlock()
            source.cancel()
            self.onExit?(code)
        }
        source.resume()
        watcher = source
    }

    /// Ask the engine and its children to stop; insist after 3 seconds.
    func stop() {
        guard isRunning else { return }
        Log.write("stopping the engine")
        onExit = nil
        kill(-pid, SIGTERM)
        let deadline = Date().addingTimeInterval(3)
        while !hasExited && Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
        if !hasExited { kill(-pid, SIGKILL) }
    }
}

/// What the engine's own updater is doing (core/updater.py publishes it).
func updaterStatus(since start: Date) -> (phase: String, message: String, percent: Double?)? {
    let file = Config.dataDir.appendingPathComponent("updater_status.json")
    guard let data = try? Data(contentsOf: file),
          let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
          let phase = json["phase"] as? String,
          let stamp = (json["ts"] as? NSNumber)?.doubleValue,
          stamp >= start.timeIntervalSince1970 - 1
    else { return nil }
    return (phase, json["message"] as? String ?? "", (json["percent"] as? NSNumber)?.doubleValue)
}

// MARK: - Control window

enum Palette {
    static func rgb(_ hex: Int) -> NSColor {
        NSColor(srgbRed: CGFloat((hex >> 16) & 0xff) / 255, green: CGFloat((hex >> 8) & 0xff) / 255,
                blue: CGFloat(hex & 0xff) / 255, alpha: 1)
    }
    // Same colours as the Windows control window (src-tauri/splash.html) and
    // the Tk one (launcher.py).
    static let background = rgb(0x25101a)
    static let text = rgb(0xe8d0d5)
    static let red = rgb(0xe41b36)
    static let muted = rgb(0x8a7077)
    static let dim = rgb(0x5c4248)
    static let green = rgb(0x3ddc84)
    static let warning = rgb(0xffb347)
}

final class FlippedView: NSView {
    override var isFlipped: Bool { true }
}

/// Red bar on a dark trough, like the Windows and Tk control windows.
final class ProgressBar: NSView {
    /// 0...1, or nil for "working, no measure" (a sliding segment).
    var fraction: Double? {
        didSet {
            if fraction == nil { startSliding() } else { stopSliding() }
            needsDisplay = true
        }
    }
    private var timer: Timer?
    private var phase: CGFloat = 0

    private func startSliding() {
        guard timer == nil else { return }
        timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 30, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            self.phase = (self.phase + 0.012).truncatingRemainder(dividingBy: 1)
            self.needsDisplay = true
        }
    }

    private func stopSliding() {
        timer?.invalidate()
        timer = nil
    }

    override func viewDidMoveToWindow() {
        if window == nil { stopSliding() }
    }

    override func draw(_ dirtyRect: NSRect) {
        let radius = bounds.height / 2
        Palette.rgb(0x3a1a24).setFill()
        NSBezierPath(roundedRect: bounds, xRadius: radius, yRadius: radius).fill()
        var fill = bounds
        if let fraction = fraction {
            fill.size.width = bounds.width * CGFloat(min(max(fraction, 0), 1))
        } else {
            let segment = bounds.width * 0.3
            fill.origin.x = (bounds.width + segment) * phase - segment
            fill.size.width = segment
        }
        guard fill.width > 0 else { return }
        NSBezierPath(roundedRect: bounds, xRadius: radius, yRadius: radius).addClip()
        Palette.red.setFill()
        NSBezierPath(roundedRect: fill, xRadius: radius, yRadius: radius).fill()
    }
}

final class FlatButton: NSButton {
    init(_ title: String, primary: Bool, target: AnyObject, action: Selector) {
        super.init(frame: .zero)
        isBordered = false
        wantsLayer = true
        layer?.cornerRadius = 6
        layer?.backgroundColor = (primary ? Palette.red : NSColor.clear).cgColor
        layer?.borderWidth = primary ? 0 : 1
        layer?.borderColor = Palette.dim.cgColor
        attributedTitle = NSAttributedString(string: title, attributes: [
            .foregroundColor: primary ? NSColor.white : Palette.text,
            .font: NSFont.systemFont(ofSize: 13, weight: primary ? .semibold : .regular),
        ])
        self.target = target
        self.action = action
    }
    required init?(coder: NSCoder) { fatalError() }
}

final class ControlWindow: NSObject {
    let window: NSWindow
    private let width: CGFloat = 520
    private let height: CGFloat = 360

    private let status = ControlWindow.label(size: 13, color: Palette.text)
    private let progress = ProgressBar()
    private let detail = ControlWindow.label(size: 11, color: Palette.muted)

    private let dot = NSView()
    private let runningLabel = ControlWindow.label(size: 14, color: Palette.text)
    private var link: NSButton!
    private var openButton: FlatButton!
    private var quitButton: FlatButton!
    private var notice: NSButton!
    private let footer = ControlWindow.label(size: 11, color: Palette.dim)

    private let errorText = ControlWindow.label(size: 12, color: Palette.text)
    private var retryButton: FlatButton!
    private var logButton: FlatButton!
    private var errorQuitButton: FlatButton!

    private var setupViews: [NSView] = []
    private var runningViews: [NSView] = []
    private var errorViews: [NSView] = []
    private var noticeURL: URL?
    private var snapshots = 0
    private var lastSnapshot = ""

    static func label(size: CGFloat, color: NSColor, weight: NSFont.Weight = .regular) -> NSTextField {
        let field = NSTextField(wrappingLabelWithString: "")
        field.font = NSFont.systemFont(ofSize: size, weight: weight)
        field.textColor = color
        field.alignment = .center
        field.isSelectable = false
        field.drawsBackground = false
        return field
    }

    init(controller: AppDelegate) {
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: width, height: height),
                          styleMask: [.titled, .closable, .miniaturizable],
                          backing: .buffered, defer: false)
        super.init()
        window.title = Config.appName
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = Palette.background
        window.isReleasedWhenClosed = false
        window.center()

        let root = FlippedView(frame: NSRect(x: 0, y: 0, width: width, height: height))
        root.wantsLayer = true
        root.layer?.backgroundColor = Palette.background.cgColor
        window.contentView = root
        func place(_ view: NSView, _ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat) {
            view.frame = NSRect(x: x, y: y, width: w, height: h)
            root.addSubview(view)
        }
        let margin: CGFloat = 30
        let inner = width - 2 * margin

        let wordmark = ControlWindow.label(size: 26, color: Palette.red, weight: .heavy)
        wordmark.stringValue = "STEMTUBE DESKTOP"
        place(wordmark, margin, 34, inner, 34)
        let tagline = ControlWindow.label(size: 12, color: Palette.muted)
        tagline.stringValue = "StemTube runs in your web browser"
        place(tagline, margin, 72, inner, 18)

        // setup
        place(status, margin, 130, inner, 40)
        place(progress, 70, 184, width - 140, 8)
        place(detail, margin, 204, inner, 36)
        setupViews = [status, progress, detail]

        // running
        dot.wantsLayer = true
        dot.layer?.backgroundColor = Palette.green.cgColor
        dot.layer?.cornerRadius = 5
        place(dot, 0, 0, 10, 10)
        runningLabel.alignment = .left
        runningLabel.stringValue = "StemTube is running"
        runningLabel.sizeToFit()
        let rowWidth = 10 + 8 + runningLabel.frame.width
        let rowX = (width - rowWidth) / 2
        dot.frame.origin = NSPoint(x: rowX, y: 127)
        place(runningLabel, rowX + 18, 122, runningLabel.frame.width + 4, 20)

        link = NSButton(title: "", target: controller, action: #selector(AppDelegate.openInBrowser))
        link.isBordered = false
        link.attributedTitle = NSAttributedString(string: Config.appURL.absoluteString, attributes: [
            .foregroundColor: Palette.red,
            .font: NSFont.monospacedSystemFont(ofSize: 12, weight: .regular),
        ])
        place(link, margin, 150, inner, 22)

        openButton = FlatButton("Open in browser", primary: true, target: controller,
                                action: #selector(AppDelegate.openInBrowser))
        quitButton = FlatButton("Quit StemTube", primary: false, target: controller,
                                action: #selector(AppDelegate.quit))
        place(openButton, width / 2 - 160 - 6, 192, 160, 34)
        place(quitButton, width / 2 + 6, 192, 160, 34)

        notice = NSButton(title: "", target: self, action: #selector(openNotice))
        notice.isBordered = false
        place(notice, margin, 240, inner, 20)
        notice.isHidden = true

        footer.stringValue = "Keep this window open while you use StemTube.\nClosing it stops the engine and ends your session."
        place(footer, margin, 296, inner, 36)
        runningViews = [dot, runningLabel, link, openButton, quitButton, footer]

        // error
        place(errorText, margin, 112, inner, 100)
        retryButton = FlatButton("Try again", primary: true, target: controller,
                                 action: #selector(AppDelegate.retry))
        logButton = FlatButton("Show logs", primary: false, target: controller,
                               action: #selector(AppDelegate.showLogs))
        errorQuitButton = FlatButton("Quit", primary: false, target: controller,
                                     action: #selector(AppDelegate.quit))
        place(retryButton, width / 2 - 195, 232, 124, 34)
        place(logButton, width / 2 - 62, 232, 124, 34)
        place(errorQuitButton, width / 2 + 71, 232, 124, 34)
        errorViews = [errorText, retryButton, logButton, errorQuitButton]

        show(only: setupViews)
    }

    private func show(only group: [NSView]) {
        if group != setupViews { progress.fraction = 0 }      // stops the sliding timer
        for view in setupViews + runningViews + errorViews { view.isHidden = true }
        notice.isHidden = true
        for view in group { view.isHidden = false }
    }

    /// Setup / progress state. percent nil = indeterminate bar.
    func showSetup(_ message: String, percent: Double? = nil, detail text: String = "") {
        show(only: setupViews)
        status.stringValue = message
        detail.stringValue = text
        progress.fraction = percent.map { $0 / 100 }
        snapshot("setup-" + String(message.prefix(24)))
    }

    func showRunning(notice text: String?, url: URL?) {
        show(only: runningViews)
        if let text = text, let url = url {
            noticeURL = url
            notice.attributedTitle = NSAttributedString(string: text, attributes: [
                .foregroundColor: Palette.warning,
                .font: NSFont.systemFont(ofSize: 11),
                .underlineStyle: NSUnderlineStyle.single.rawValue,
            ])
            notice.isHidden = false
        }
        snapshot("running")
    }

    func showError(_ message: String) {
        show(only: errorViews)
        errorText.stringValue = message
        snapshot("error")
    }

    @objc private func openNotice() {
        if let url = noticeURL { NSWorkspace.shared.open(url) }
    }

    /// Testing aid: with STEMTUBE_SHELL_SNAPSHOT_DIR set, every new state of
    /// the window is written there as a PNG (no screen-recording permission
    /// needed — the view draws itself into the file).
    private func snapshot(_ name: String) {
        guard let directory = Config.env["STEMTUBE_SHELL_SNAPSHOT_DIR"], name != lastSnapshot,
              let view = window.contentView else { return }
        lastSnapshot = name
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { [self] in
            guard let image = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return }
            view.cacheDisplay(in: view.bounds, to: image)
            snapshots += 1
            let safe = name.map { $0.isLetter || $0.isNumber ? $0 : "-" }
            let file = URL(fileURLWithPath: directory)
                .appendingPathComponent(String(format: "%02d-", snapshots) + String(safe) + ".png")
            try? image.representation(using: .png, properties: [:])?.write(to: file)
        }
    }
}

// MARK: - Application

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var ui: ControlWindow!
    private let work = DispatchQueue(label: "stemtube.flow")
    private var engine: EngineProcess?
    private var index: EngineIndex?
    private var busy = false
    private var signals: [DispatchSourceSignal] = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        Log.write("=== StemTube Desktop shell \(Config.shellVersion) on macOS \(macOSVersionString()) \(hardwareArch()) ===")
        buildMenu()
        ui = ControlWindow(controller: self)
        ui.window.delegate = self
        ui.window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        // A kill (logout, `kill`) must stop the engine too.
        for number in [SIGTERM, SIGINT, SIGHUP] {
            signal(number, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
            source.setEventHandler { NSApp.terminate(nil) }
            source.resume()
            signals.append(source)
        }
        startFlow(reinstall: false)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        ui.window.makeKeyAndOrderFront(nil)
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        engine?.stop()
        Log.write("shell quits")
    }

    // MARK: flow

    private func setup(_ message: String, percent: Double? = nil, detail: String = "") {
        DispatchQueue.main.async { self.ui.showSetup(message, percent: percent, detail: detail) }
    }

    private func startFlow(reinstall: Bool) {
        guard !busy else { return }
        busy = true
        ui.showSetup("Checking the engine…")
        work.async {
            do {
                try self.prepareEngine(reinstall: reinstall)
                try self.launchEngine()
                DispatchQueue.main.async {
                    self.busy = false
                    var text: String?
                    if let latest = self.index?.appVersion,
                       Config.shellVersion.compare(latest, options: .numeric) == .orderedAscending {
                        text = "StemTube Desktop \(latest) is available — download it"
                    }
                    self.ui.showRunning(notice: text, url: self.index?.appURL)
                    self.openInBrowser()
                }
            } catch {
                Log.write("FAILED: \(describe(error))")
                DispatchQueue.main.async {
                    self.busy = false
                    self.ui.showError(describe(error))
                }
            }
        }
    }

    /// Make sure a usable engine is installed; replace it when a newer
    /// generation is published.
    private func prepareEngine(reinstall: Bool) throws {
        let arch = hardwareArch()
        var installed = installedEngine()
        if let found = installed, found.arch != arch {
            Log.write("installed engine is for \(found.arch), this Mac is \(arch): replacing it")
            installed = nil
        }
        index = fetchIndex()
        Log.write("engine installed: \(installed.map { "generation \($0.generation), commit \($0.commit)" } ?? "none"); "
                  + "published: \(index.map { "generation \($0.generation)" } ?? "index unreachable")")

        let required = reinstall || installed == nil || installed!.generation < Config.minEngineGeneration
        let newer = installed != nil && (index?.generation ?? 0) > installed!.generation
        guard required || newer else { return }

        var source = index?.sources[arch]
        if source == nil && index == nil && required {
            // No index (blocked, or GitHub raw is down): the latest release.
            let name = "StemTube-engine-macos-\(arch).tar.gz"
            source = EngineSource(url: URL(string: "\(Config.fallbackBase)/\(name)")!,
                                  sha256: nil, size: nil, minMacOS: nil)
        }
        guard var chosen = source else {
            if !required { return }
            // Say which Macs, and that there is a way meanwhile: this is the
            // whole first-launch experience of a Mac without an engine.
            let macs = arch == "arm64" ? "Apple Silicon Macs (M1 and later)" : "this Mac (\(arch))"
            throw ShellError("The StemTube engine for \(macs) is not published yet. "
                             + "Meanwhile StemTube can run there from source: see docs/MACOS.md "
                             + "on github.com/benasterisk/stemtube-desktop-app.")
        }
        do {
            if chosen.sha256 == nil {
                let sidecar = URL(string: chosen.url.absoluteString + ".sha256")!
                guard let data = fetch(sidecar, timeout: 15),
                      let token = String(data: data, encoding: .utf8)?.split(whereSeparator: { $0 == " " || $0 == "\n" }).first,
                      token.count == 64 else {
                    throw ShellError("StemTube needs to download its engine (one time) and could not reach the download server. Check your internet connection, then try again.")
                }
                chosen.sha256 = token.lowercased()
            }
            try installEngine(from: chosen, replacing: installed != nil)
        } catch {
            if required { throw error }
            Log.write("engine upgrade failed, keeping the installed one: \(describe(error))")
        }
    }

    private func installEngine(from source: EngineSource, replacing: Bool) throws {
        let fm = FileManager.default
        if let floor = source.minMacOS, !macOSIsAtLeast(floor) {
            throw ShellError("This Mac runs macOS \(macOSVersionString()). The StemTube engine needs macOS \(floor) or later.")
        }
        try fm.createDirectory(at: Config.downloadDir, withIntermediateDirectories: true)
        if let size = source.size,
           let free = (try? Config.supportDir.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]))?
               .volumeAvailableCapacityForImportantUsage {
            let needed = size * 4 + 500_000_000          // archive + unpacked tree + margin
            if free < needed {
                throw ShellError("Not enough free disk space: StemTube needs about \(megabytes(needed)), \(megabytes(free)) are available.")
            }
        }

        let what = replacing ? "Updating the StemTube engine" : "Downloading the StemTube engine"
        let archive = Config.downloadDir.appendingPathComponent(source.url.lastPathComponent)

        // An archive left by an interrupted install is reused if it is intact.
        var haveArchive = false
        if fm.fileExists(atPath: archive.path) {
            setup("Checking the downloaded engine…", percent: 0)
            let digest = try sha256(of: archive) { self.setup("Checking the downloaded engine…", percent: $0 * 100) }
            haveArchive = digest == source.sha256
            if !haveArchive { try? fm.removeItem(at: archive) }
        }
        if !haveArchive {
            Log.write("downloading \(source.url.absoluteString)")
            setup("\(what)…", percent: nil, detail: "One-time download. StemTube works offline afterwards.")
            let downloader = Downloader(destination: archive)
            var lastShown = Date.distantPast
            downloader.onProgress = { done, total in
                guard Date().timeIntervalSince(lastShown) > 0.2 else { return }
                lastShown = Date()
                let expected = total > 0 ? total : (source.size ?? 0)
                if expected > 0 {
                    self.setup("\(what)…", percent: Double(done) / Double(expected) * 100,
                               detail: "\(megabytes(done)) of \(megabytes(expected))")
                } else {
                    self.setup("\(what)…", percent: nil, detail: megabytes(done))
                }
            }
            try downloader.download(source.url)
            setup("Verifying the download…", percent: 0)
            let digest = try sha256(of: archive) { self.setup("Verifying the download…", percent: $0 * 100) }
            guard digest == source.sha256 else {
                try? fm.removeItem(at: archive)
                Log.write("sha256 mismatch: got \(digest), expected \(source.sha256 ?? "?")")
                throw ShellError("The downloaded engine is damaged (checksum mismatch). Try again.")
            }
        }

        // Unpack beside the final place, then swap: an interrupted install
        // never leaves a half-written engine where a working one was.
        let staging = Config.supportDir.appendingPathComponent("engine.new", isDirectory: true)
        let retired = Config.supportDir.appendingPathComponent("engine.old", isDirectory: true)
        try? fm.removeItem(at: staging)
        try? fm.removeItem(at: retired)
        try fm.createDirectory(at: staging, withIntermediateDirectories: true)
        var lastShown = Date.distantPast
        try unpack(archive, into: staging) { fraction in
            guard Date().timeIntervalSince(lastShown) > 0.2 else { return }
            lastShown = Date()
            self.setup("Installing the engine…", percent: fraction * 100)
        }
        let unpacked = staging.appendingPathComponent("engine", isDirectory: true)
        guard fm.fileExists(atPath: unpacked.appendingPathComponent("stemtube-engine.json").path),
              fm.fileExists(atPath: unpacked.appendingPathComponent("run.sh").path) else {
            try? fm.removeItem(at: staging)
            try? fm.removeItem(at: archive)
            throw ShellError("The downloaded file is not a StemTube engine. Try again.")
        }
        setup("Finishing the installation…")
        EngineProcess.stopStrays()
        if fm.fileExists(atPath: Config.engineDir.path) {
            try fm.moveItem(at: Config.engineDir, to: retired)
        }
        try fm.moveItem(at: unpacked, to: Config.engineDir)
        try? fm.removeItem(at: retired)
        try? fm.removeItem(at: staging)
        try? fm.removeItem(at: archive)
        try? fm.removeItem(at: Config.downloadDir)
        Log.write("engine installed: \(installedEngine().map { "generation \($0.generation), commit \($0.commit)" } ?? "INVALID")")
    }

    private func launchEngine() throws {
        guard installedEngine() != nil else {
            throw ShellError("The StemTube engine is missing or incomplete. Use “Try again” to download it.")
        }
        EngineProcess.stopStrays()
        if portIsOpen() {
            throw ShellError("Port \(Config.port) is already used by another program — probably another copy of StemTube. Quit it, then try again.")
        }
        try? FileManager.default.removeItem(at: Config.dataDir.appendingPathComponent("updater_status.json"))

        // Without bytecode caches (a new engine) Python compiles every module
        // it imports: the first start is slow, later ones are not.
        let cache = Config.engineDir.appendingPathComponent("app/core/__pycache__")
        let firstStart = !FileManager.default.fileExists(atPath: cache.path)
        let hint = firstStart ? "The first start takes a minute or two." : ""
        setup("Starting StemTube…", detail: hint)

        let started = Date()
        let process = EngineProcess()
        process.onExit = { [weak self] _ in
            DispatchQueue.main.async { self?.engineStopped(process) }
        }
        try process.start()
        engine = process

        var updating = false
        while Date().timeIntervalSince(started) < Config.startupTimeout {
            if process.hasExited {
                throw ShellError("The StemTube engine stopped while starting. “Show logs” opens the folder with the details (engine.log).")
            }
            if portIsOpen() {
                Log.write(String(format: "web interface ready after %.0f s", Date().timeIntervalSince(started)))
                return
            }
            if let update = updaterStatus(since: started) {
                switch update.phase {
                case "downloading", "applying", "installing_deps":
                    updating = true
                    setup("Updating StemTube…", percent: update.percent, detail: update.message)
                case "done":
                    updating = true
                    setup("Update installed — restarting StemTube…")
                default:
                    if updating { setup("Starting StemTube…", detail: hint) }
                }
            }
            Thread.sleep(forTimeInterval: 0.4)
        }
        process.stop()
        throw ShellError("StemTube did not start within \(Int(Config.startupTimeout / 60)) minutes. “Show logs” opens the folder with the details (engine.log).")
    }

    /// The engine process ended on its own.
    private func engineStopped(_ process: EngineProcess) {
        guard engine === process, !busy else { return }   // during startup the flow reports it
        engine = nil
        ui.showError("The StemTube engine stopped unexpectedly. “Try again” restarts it; “Show logs” opens the folder with the details (engine.log).")
        ui.window.makeKeyAndOrderFront(nil)
    }

    // MARK: actions

    @objc func openInBrowser() {
        if Config.env["STEMTUBE_NO_BROWSER"] == "1" { return }
        NSWorkspace.shared.open(Config.appURL)
    }

    @objc func quit() { NSApp.terminate(nil) }

    @objc func retry() {
        engine?.stop()
        engine = nil
        startFlow(reinstall: false)
    }

    @objc func showLogs() {
        try? FileManager.default.createDirectory(at: Config.logsDir, withIntermediateDirectories: true)
        NSWorkspace.shared.open(Config.logsDir)
    }

    @objc func showData() {
        try? FileManager.default.createDirectory(at: Config.dataDir, withIntermediateDirectories: true)
        NSWorkspace.shared.open(Config.dataDir)
    }

    @objc func reinstallEngine() {
        guard !busy else { return }
        let alert = NSAlert()
        alert.messageText = "Reinstall the StemTube engine?"
        alert.informativeText = "The engine is downloaded and installed again. Your library, your stems and your settings are kept."
        alert.addButton(withTitle: "Reinstall")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        engine?.stop()
        engine = nil
        startFlow(reinstall: true)
    }

    // MARK: menu

    private func buildMenu() {
        let main = NSMenu()

        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About \(Config.appName)",
                        action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide \(Config.appName)", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let others = appMenu.addItem(withTitle: "Hide Others",
                                     action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        others.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: "Show All", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit \(Config.appName)", action: #selector(quit), keyEquivalent: "q").target = self
        appItem.submenu = appMenu
        main.addItem(appItem)

        let windowItem = NSMenuItem()
        let windowMenu = NSMenu(title: "Window")
        windowMenu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windowItem.submenu = windowMenu
        main.addItem(windowItem)

        let helpItem = NSMenuItem()
        let helpMenu = NSMenu(title: "Help")
        helpMenu.addItem(withTitle: "Open StemTube in Browser", action: #selector(openInBrowser), keyEquivalent: "o").target = self
        helpMenu.addItem(.separator())
        helpMenu.addItem(withTitle: "Show Logs", action: #selector(showLogs), keyEquivalent: "l").target = self
        helpMenu.addItem(withTitle: "Show Library and Settings Folder", action: #selector(showData), keyEquivalent: "").target = self
        helpMenu.addItem(.separator())
        helpMenu.addItem(withTitle: "Reinstall Engine…", action: #selector(reinstallEngine), keyEquivalent: "").target = self
        helpItem.submenu = helpMenu
        main.addItem(helpItem)

        NSApp.mainMenu = main
        NSApp.windowsMenu = windowMenu
    }
}

// MARK: - Entry point

signal(SIGPIPE, SIG_IGN)   // a dying `tar` must not take the app with it

// One instance: a second launch brings the first one forward.
if let identifier = Bundle.main.bundleIdentifier {
    let others = NSRunningApplication.runningApplications(withBundleIdentifier: identifier)
        .filter { $0.processIdentifier != ProcessInfo.processInfo.processIdentifier }
    if let first = others.first {
        first.activate(options: [])
        exit(0)
    }
}

let application = NSApplication.shared
let delegate = AppDelegate()
application.delegate = delegate
application.setActivationPolicy(.regular)
application.run()
