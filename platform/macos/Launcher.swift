import AppKit
import Darwin
import Foundation

// 只管理同目录的服务。音频、授权和任务状态都由 Python 端负责。
final class Launcher: NSObject, NSApplicationDelegate {
    static let name = Bundle.main.object(forInfoDictionaryKey: "CFBundleName") as? String ?? "伴奏工坊"
    static let state = Bundle.main.object(forInfoDictionaryKey: "StudioDataFolder") as? String ?? "BackingStudio"
    let base = Bundle.main.resourceURL!.appendingPathComponent("program", isDirectory:true)
    let dataFolder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent(Launcher.state, isDirectory:true)
    let check = CommandLine.arguments.contains("--check-launch")
    let server = Process()
    let output = Pipe()
    var item: NSStatusItem!
    let entry = NSMenuItem(title: "正在启动伴奏工坊…", action: nil, keyEquivalent: "")
    var address: URL?
    var closing = false
    var checked = false
    var buffer = Data()
    var runtimeLock: FileHandle?

    // 跨过环境准备和服务退出两个阶段。安装器使用同一文件的独占锁。
    func acquireLock() -> Bool {
        do {
            try FileManager.default.createDirectory(at: dataFolder, withIntermediateDirectories: true)
        } catch { return false }
        let path = dataFolder.appendingPathComponent(".runtime.lock").path
        let fd = Darwin.open(path, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { return false }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        guard flock(fd, LOCK_SH | LOCK_NB) == 0 else { return false }
        runtimeLock = handle
        return true
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard acquireLock() else {
            if check { exit(1) }
            let alert = NSAlert()
            alert.messageText = "暂时无法启动伴奏工坊"
            alert.informativeText = "请等待安装完成，或检查本机数据目录的写入权限后重试。"
            NSApp.activate(ignoringOtherApps: true)
            alert.runModal()
            NSApp.terminate(nil)
            return
        }
        if !check {
            item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
            item.button?.image = NSImage(systemSymbolName: "waveform", accessibilityDescription: "伴奏工坊")
            item.button?.toolTip = Launcher.name
            let menu = NSMenu()
            menu.addItem(entry)
            entry.target = self
            let folder = menu.addItem(withTitle: "显示本机数据目录", action: #selector(showFolder), keyEquivalent: "")
            folder.target = self
            menu.addItem(.separator())
            let quit = menu.addItem(withTitle: "退出\(Launcher.name)…", action: #selector(quitApp), keyEquivalent: "q")
            quit.target = self
            item.menu = menu
        }
        let script = base.appendingPathComponent("启动伴奏工坊.command")
        server.executableURL = URL(fileURLWithPath: "/bin/bash")
        server.currentDirectoryURL = base
        var environment = ProcessInfo.processInfo.environment
        environment["STUDIO_DATA_DIR"] = dataFolder.path
        server.environment = environment
        server.arguments = [script.path, "--no-open"]
        server.standardInput = FileHandle.nullDevice
        server.standardOutput = output
        server.standardError = output
        output.fileHandleForReading.readabilityHandler = { [weak self] stream in
            let data = stream.availableData
            if data.isEmpty {
                stream.readabilityHandler = nil
                return
            }
            DispatchQueue.main.async { self?.receive(data) }
        }
        server.terminationHandler = { [weak self] process in
            let status = process.terminationStatus
            // terminateLater 等待的是模态运行循环，不能继续依赖正在执行 terminate 的主队列。
            RunLoop.main.perform(inModes: [.default, .modalPanel, .eventTracking]) {
                self?.finished(status)
            }
        }
        do { try server.run() }
        catch { finished(1) }
    }

    func receive(_ data: Data) {
        guard address == nil, !closing else { return }
        buffer.append(data)
        // 启动器只接受服务打印的回环地址，不把工具的其他输出写到磁盘。
        while let end = buffer.firstIndex(of: 10) {
            let line = String(decoding: buffer[..<end], as: UTF8.self)
            buffer.removeSubrange(...end)
            if line.hasPrefix("正在获取 ") { entry.title = "正在下载分离模型…" }
            if line.hasPrefix("正在准备 ") { entry.title = "正在准备本机工具…" }
            guard line.hasPrefix("伴奏工坊  http://127.0.0.1:"),
                  let raw = line.split(separator: " ").last, let url = URL(string: String(raw)),
                  url.scheme == "http", url.host == "127.0.0.1", url.port != nil, url.path == "/"
            else { continue }
            address = url
            buffer.removeAll()
            if check {
                URLSession.shared.dataTask(with: url) { [weak self] data, response, _ in
                    let ok = (response as? HTTPURLResponse)?.statusCode == 200
                        && String(decoding: data ?? Data(), as: UTF8.self).contains("<title>伴奏工坊</title>")
                    DispatchQueue.main.async {
                        self?.checked = ok
                        NSApp.terminate(nil)
                    }
                }.resume()
            } else {
                entry.title = "打开\(Launcher.name)"
                entry.action = #selector(openApp)
                openApp()
            }
            return
        }
        if buffer.count > 16384 { buffer.removeAll() }
    }

    @objc func openApp() {
        if let url = address, !closing { NSWorkspace.shared.open(url) }
    }
    @objc func showFolder() { NSWorkspace.shared.open(dataFolder) }
    @objc func quitApp() { NSApp.terminate(nil) }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        openApp()
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if !server.isRunning { return .terminateNow }
        if closing { return .terminateLater }
        if !check && address != nil {
            let alert = NSAlert()
            alert.messageText = "退出\(Launcher.name)？"
            alert.informativeText = "正在制作的任务会停止，未下载的成品和临时母带会被清理。"
            alert.addButton(withTitle: "继续使用")
            alert.addButton(withTitle: "退出并清理")
            NSApp.activate(ignoringOtherApps: true)
            if alert.runModal() != .alertSecondButtonReturn { return .terminateCancel }
        }
        closing = true
        entry.title = "正在退出…"
        entry.action = nil
        let pid = server.processIdentifier
        if address == nil && getpgid(pid) == pid {
            killpg(pid, SIGTERM)
        } else {
            server.terminate()
        }
        return .terminateLater
    }

    func finished(_ status: Int32) {
        if check {
            guard checked && closing && status == 0 else { exit(1) }
            let stamp = dataFolder.appendingPathComponent("launch-check.txt")
            try? "ok \(Date().timeIntervalSince1970)".write(to:stamp,atomically:true,encoding:.utf8)
            print("启动、访问主页、正常退出均通过。")
            exit(0)
        }
        if closing {
            NSApp.reply(toApplicationShouldTerminate: true)
            return
        }
        let alert = NSAlert()
        alert.messageText = address == nil ? "未能启动伴奏工坊" : "本机服务已停止"
        alert.informativeText = "请检查可用空间和网络，或从项目目录运行「启动伴奏工坊.command」查看详细进度。"
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
        NSApp.terminate(nil)
    }
}

let application = NSApplication.shared
let launcher = Launcher()
application.setActivationPolicy(.accessory)
application.delegate = launcher
application.run()
