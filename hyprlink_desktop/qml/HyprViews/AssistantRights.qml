import HyprCore
import HyprUi

// What the assistant may use. Shell commands still need an approval each time.
Segmented {
    checks: true
    segmentHeight: 42
    chosen: (key) => Boolean(Api.aiConfig[key])
    options: [
        { value: "screen_context", label: "Windows", icon: "web_asset" },
        { value: "attach_screenshot", label: "Screen", icon: "screenshot_monitor" },
        { value: "system_actions", label: "Terminal", icon: "terminal" },
        { value: "memory_writes", label: "Memory", icon: "memory" }
    ]
    base: Theme.container
    onPicked: (key) => Api.saveAiConfig({ [key]: !Api.aiConfig[key] }, "")
}
