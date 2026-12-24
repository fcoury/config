-- Key bindings from ~/.tmux.conf, plus the tmux defaults they build on.

-- Prefix: Ctrl+S, pressed twice to send it to the program.
rex.bind("ctrl+s>ctrl+s", "pane.send_key", { key = "ctrl+s" })
rex.bind("ctrl+s>g", "client.config.reload")

-- Sessions. In tmux, o is sessionx and w is the window tree.
rex.bind("ctrl+s>o", "session.switch")
rex.bind("ctrl+s>w", "session.switch")

-- Windows are tabs here.
for index = 1, 9 do
  rex.bind("alt+" .. index, "client.tab.goto", { index = index })
  rex.bind("ctrl+s>" .. index, "client.tab.goto", { index = index })
end
rex.bind("ctrl+s>p", "client.tab.previous")
rex.bind("ctrl+s>n", "client.tab.next")
rex.bind("ctrl+s>,", "client.tab.rename")

-- Panes.
rex.bind("ctrl+s>d", "pane.split", { direction = "right" })
rex.bind("ctrl+s>s", "pane.split", { direction = "down" })
rex.bind("ctrl+s>x", "pane.close")
rex.bind("ctrl+s>z", "pane.zoom")
rex.bind("ctrl+s>h", "pane.focus", { direction = "left" })
rex.bind("ctrl+s>j", "pane.focus", { direction = "down" })
rex.bind("ctrl+s>k", "pane.focus", { direction = "up" })
rex.bind("ctrl+s>l", "pane.focus", { direction = "right" })
rex.bind("ctrl+s>shift+h", "pane.resize", { direction = "left", amount = 5 })
rex.bind("ctrl+s>shift+j", "pane.resize", { direction = "down", amount = 5 })
rex.bind("ctrl+s>shift+k", "pane.resize", { direction = "up", amount = 5 })
rex.bind("ctrl+s>shift+l", "pane.resize", { direction = "right", amount = 5 })
rex.bind("ctrl+s>shift+[", "pane.move", { direction = "left" })
rex.bind("ctrl+s>shift+]", "pane.move", { direction = "right" })

-- Scrollback.
rex.bind("ctrl+s>[", "pane.copy_mode.enter")
rex.bind("alt+k", "com.superlogical.terminal.clear")
