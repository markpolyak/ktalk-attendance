// Дамп UI-дерева приложения «Толк» (Electron) через macOS Accessibility API.
// Печатает TSV: frame<TAB>role<TAB>текст.
// Требует разрешения Accessibility для приложения, из которого запущен процесс.

import Foundation
import ApplicationServices
import AppKit

func attr(_ el: AXUIElement, _ name: String) -> CFTypeRef? {
    var v: CFTypeRef?
    return AXUIElementCopyAttributeValue(el, name as CFString, &v) == .success ? v : nil
}

func str(_ el: AXUIElement, _ name: String) -> String? {
    guard let v = attr(el, name) else { return nil }
    if let s = v as? String { return s.isEmpty ? nil : s }
    if let n = v as? NSNumber { return n.stringValue }
    return nil
}

func frame(_ el: AXUIElement) -> CGRect? {
    guard let pv = attr(el, kAXPositionAttribute), let sv = attr(el, kAXSizeAttribute) else { return nil }
    var p = CGPoint.zero, s = CGSize.zero
    AXValueGetValue(pv as! AXValue, .cgPoint, &p)
    AXValueGetValue(sv as! AXValue, .cgSize, &s)
    return CGRect(origin: p, size: s)
}

func fail(_ code: Int32, _ msg: String) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
    exit(code)
}

guard AXIsProcessTrusted() else {
    fail(2, "NOT_TRUSTED: нет разрешения Accessibility. System Settings → Privacy & Security → Accessibility.")
}
guard let app = NSWorkspace.shared.runningApplications.first(where: {
    ($0.localizedName ?? "").contains("Толк") || ($0.bundleIdentifier ?? "").contains("ktalk")
}) else {
    fail(3, "APP_NOT_FOUND: приложение «Толк» не запущено.")
}
let pid = app.processIdentifier

// Chromium раскрывает веб-дерево только по запросу и только для активного окна.
app.activate(options: [.activateAllWindows])
Thread.sleep(forTimeInterval: 1.5)
AXUIElementSetAttributeValue(AXUIElementCreateApplication(pid), "AXManualAccessibility" as CFString, kCFBooleanTrue)

struct Node { let frame: CGRect?; let role: String; let text: String; let el: AXUIElement }

func collect() -> [Node] {
    var nodes: [Node] = []
    var n = 0
    func walk(_ el: AXUIElement, _ d: Int) {
        n += 1
        if n > 400_000 || d > 80 { return }
        let role = str(el, kAXRoleAttribute) ?? "?"
        if role == "AXMenuBar" || role == "AXMenuBarItem" || role == "AXMenu" { return }
        var t: [String] = []
        for a in [kAXValueAttribute, kAXTitleAttribute, kAXDescriptionAttribute] {
            if let s = str(el, a) { t.append(s) }
        }
        if !t.isEmpty {
            nodes.append(Node(frame: frame(el), role: role, text: t.joined(separator: " | "), el: el))
        }
        if let kids = attr(el, kAXChildrenAttribute) as? [AXUIElement] {
            for k in kids { walk(k, d + 1) }
        }
    }
    walk(AXUIElementCreateApplication(pid), 0)
    return nodes
}

// Ждём, пока Chromium отдаст веб-содержимое.
var nodes: [Node] = []
for _ in 1...8 {
    Thread.sleep(forTimeInterval: 1.0)
    nodes = collect()
    if nodes.count > 60 { break }
}
if nodes.count <= 60 {
    fail(4, "NO_WEB_TREE: не удалось получить содержимое окна. Убедитесь, что окно «Толк» открыто и не свёрнуто.")
}

func emitRaw(_ ns: [Node]) {
    for nd in ns {
        let fs = nd.frame.map { String(format: "%.0f,%.0f,%.0f,%.0f", $0.minX, $0.minY, $0.width, $0.height) } ?? ""
        print("\(fs)\t\(nd.role)\t\(nd.text)")
    }
}
// --raw: снимок дерева как есть, для диагностики.
if CommandLine.arguments.contains("--raw") { emitRaw(nodes); exit(0) }

let hasList = { (ns: [Node]) in ns.contains { $0.role == "AXHeading" && ($0.text.contains("Participants") || $0.text.contains("Участник")) } }

// Записи вида «123456 R3301».
let isuRe = try! NSRegularExpression(pattern: "^\\d{4,8}\\s+[A-Za-zА-Яа-я]\\d{3,4}")
func isISU(_ n: Node) -> Bool {
    let t = n.text.trimmingCharacters(in: .whitespaces)
    return isuRe.firstMatch(in: t, range: NSRange(t.startIndex..., in: t)) != nil
}

// Если список участников не открыт, пробуем нажать кнопку в карточке встречи.
// Chromium реагирует на это не всегда, поэтому надёжнее открыть список вручную.
if !hasList(nodes), CommandLine.arguments.contains("--press") {
    if let btn = nodes.first(where: {
        $0.role == "AXButton" && ($0.text.contains("Meeting participants") || $0.text.contains("Участник"))
    }) {
        AXUIElementPerformAction(btn.el, kAXPressAction as CFString)
        for _ in 1...5 {
            Thread.sleep(forTimeInterval: 1.0)
            nodes = collect()
            if hasList(nodes) { break }
        }
    }
}
guard hasList(nodes) else {
    fail(5, "NO_PARTICIPANTS: список участников не открыт.")
}

// Точка, над которой крутим колесо: середина видимых строк списка.
func scrollPoint(_ ns: [Node]) -> CGPoint? {
    let visible = ns.filter { isISU($0) && ($0.frame?.height ?? 0) >= 10 }
    if !visible.isEmpty {
        let xs = visible.compactMap { $0.frame?.midX }, ys = visible.compactMap { $0.frame?.midY }
        return CGPoint(x: xs.reduce(0, +) / Double(xs.count), y: ys.reduce(0, +) / Double(ys.count))
    }
    if let h = ns.first(where: { $0.role == "AXHeading" && $0.text.contains("Participants") })?.frame {
        return CGPoint(x: h.midX, y: h.maxY + 200)
    }
    return nil
}

// Список виртуализирован: строки вне видимой области в дереве отсутствуют,
// поэтому прокручиваем его и склеиваем кадры.
func scroll(_ pt: CGPoint, _ lines: Int32) {
    guard let ev = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 1,
                           wheel1: lines, wheel2: 0, wheel3: 0) else { return }
    ev.location = pt
    ev.post(tap: .cghidEventTap)
}

func emit(_ ns: [Node]) {
    print("=== FRAME ===")
    for nd in ns {
        let fs = nd.frame.map { String(format: "%.0f,%.0f,%.0f,%.0f", $0.minX, $0.minY, $0.width, $0.height) } ?? ""
        print("\(fs)\t\(nd.role)\t\(nd.text)")
    }
}

guard let pt = scrollPoint(nodes) else { fail(6, "NO_SCROLL_POINT: не удалось определить область списка.") }

// «Отпечаток» видимой части: пока список прокручивается, он меняется;
// перестал меняться — значит доехали до конца.
func visibleFingerprint(_ ns: [Node]) -> String {
    ns.filter { isISU($0) && ($0.frame?.height ?? 0) >= 10 }
      .map { $0.text }.sorted().joined(separator: "|")
}

// Сначала к началу списка — пользователь мог пролистать его раньше.
Thread.sleep(forTimeInterval: 1.0)
for _ in 1...30 { scroll(pt, 10); Thread.sleep(forTimeInterval: 0.06) }
Thread.sleep(forTimeInterval: 1.2)
nodes = collect()
emit(nodes)

// Затем вниз до конца списка.
var lastFP = visibleFingerprint(nodes)
var idle = 0
var total = nodes.filter(isISU).count
for _ in 1...90 {
    scroll(pt, -4)
    Thread.sleep(forTimeInterval: 0.4)
    let fresh = collect()
    emit(fresh)
    total = max(total, fresh.filter(isISU).count)
    let fp = visibleFingerprint(fresh)
    idle = (fp == lastFP) ? idle + 1 : 0
    lastFP = fp
    if idle >= 3 { break }
}
FileHandle.standardError.write("participants_rows=\(total)\n".data(using: .utf8)!)
