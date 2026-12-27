import HyprCore
import HyprUi

// What the assistant may use. Shell commands still need an approval each time.
Segmented {
    checks: true
    segmentHeight: 42
    chosen: (key) => Boolean(Api.aiConfig[key])
    options: [
        { value: "screen_context", label: I18n.tr("Windows"), icon: "web_asset" },
        { value: "attach_screenshot", label: I18n.tr("Screen"), icon: "screenshot_monitor" },
        { value: "system_actions", label: I18n.tr("Terminal"), icon: "terminal" },
        { value: "memory_writes", label: I18n.tr("Memory"), icon: "memory" }
    ]
    base: Theme.container
    onPicked: (key) => Api.saveAiConfig({ [key]: !Api.aiConfig[key] }, "")
}
