# tools

A collection of small personal tools.

| Tool | What it does |
|------|--------------|
| [**Planner/**](Planner/) | Cross-platform (Linux/Windows/Mac) daily & weekly planner app. Drag-and-drop time blocking, repeating tasks, week and 3-day views. Electron. |
| [**pubmed-scraper/**](pubmed-scraper/) | On-demand PubMed scraper that finds new articles matching configured searches and writes them to CSV/text with APA-style citations. Python. |
| [**seal-pomodoro/**](seal-pomodoro/) | Pomodoro timer that lives on the desktop as a frameless, always-on-top harbour seal. Countdown on its flank, click to start, drag to move. Python + GTK. |

## Install (Linux)

```bash
git clone https://github.com/Con90/tools.git
cd tools
./install.sh                 # everything
./install.sh pubmed seal     # or just some: planner, pubmed, seal
```

This sets up each tool's dependencies inside its own folder and adds launchers
to the applications menu and the desktop. Nothing is installed system-wide and
sudo isn't needed. If a system package is missing, the installer prints the
`apt install` command for it, skips that tool and installs the rest; run it
again afterwards. Re-running is always safe.

System packages each tool needs (preinstalled on most Mint/Ubuntu desktops,
except Node.js):

| Tool | Needs |
|------|-------|
| Planner | `nodejs npm` |
| pubmed-scraper | `python3 python3-venv` |
| seal-pomodoro | `python3-gi python3-gi-cairo gir1.2-gtk-3.0` |

The launchers point at wherever you cloned the repo, so if you move the folder,
run `./install.sh` again.

Each folder has its own README with usage instructions.
