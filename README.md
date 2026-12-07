# NetMeter

**A lightweight, privacy-focused internet usage monitor for Windows 10 and 11.**

NetMeter is a desktop application built with Python that helps you monitor your real-time internet usage. Track download and upload speeds, monitor individual network adapters, visualize network activity, and keep track of your daily and total bandwidth consumption.

Featuring a fully Persian, right-to-left interface, real-time charts, customizable data usage limits, and local data storage.

**Your data stays on your device. No telemetry, no cloud services, no external connections.**

[فارسی (Persian)](README.fa.md) | **English**

## Features

- **Real-time Speed Monitoring:** Track download and upload speeds simultaneously in KB/s and MB/s.
- **Detailed Usage Statistics:** Monitor session download, upload, and total traffic, as well as daily and lifetime usage.
- **Live Network Chart:** Visualize the last 60 seconds of network activity with automatic scaling and separate download/upload colors.
- **Network Adapter Monitoring:** Automatically detect active network adapters or manually select a specific adapter. Ideal for monitoring mobile hotspots.
- **Wi-Fi Information:** Display the connected Wi-Fi SSID and signal strength using the Windows WLAN API.
- **Data Usage Limits:** Set usage limits (100 MB, 200 MB, 500 MB, or 1 GB) with progress indicators, sound alerts, and system tray notifications.
- **Usage History:** View daily bandwidth consumption with relative bar charts and export your data to CSV (compatible with Persian Excel environments).
- **System Tray Integration:** Access the main window, settings, session statistics, and exit options from the system tray.
- **Windows Startup:** Automatically launch NetMeter when you sign in to Windows, with an option to start minimized.
- **Single Instance:** Prevent multiple instances from running simultaneously.
- **Dark Theme:** A clean, lightweight interface designed for everyday use.
- **Offline Operation:** No internet connection is required after dependencies have been installed.

## Quick Start

1. Install [Python 3.10 or later](https://www.python.org/downloads/).
2. Make sure Python is added to your system PATH.
3. Double-click `run.bat`.

On the first launch, `run.bat` automatically creates a virtual environment in `.venv` and installs the required dependencies. Subsequent launches are faster.

To preview the application using simulated network traffic without monitoring actual usage:

```bat
run.bat --demo
```

## Manual Installation

Clone the repository and navigate to the project directory:

```bash
git clone https://github.com/shilfoden/NetMeter.git
cd NetMeter
```

Create and activate a virtual environment:

```bat
py -3 -m venv .venv
.venv\Scripts\activate
```

Install the dependencies:

```bash
pip install -r requirements.txt
```

Run the application:

```bash
python main.py
```

## Command-Line Options

| Option | Description |
|---|---|
| `--minimized` | Start minimized in the system tray |
| `--demo` | Generate simulated network traffic for UI testing |
| `--no-tray` | Run without a system tray icon |
| `--selftest` | Run automated tests without opening the GUI |
| `--smoke-gui out.png` | Capture the application window and exit |
| `--version` | Display the application version |

## Building the Executable

You can build a standalone Windows executable using the included build script.

1. Double-click `build_exe.bat`.
2. Wait for the build process to finish.
3. Find the generated executable in:

```text
dist\NetMeter.exe
```

The executable is portable and does not require a separate Python installation.

**Note:** The executable is built using PyInstaller and is not commercially code-signed. Windows SmartScreen or antivirus software may display a warning when running it for the first time.

## Measurement Accuracy

- Network speeds are calculated using actual byte counter differences reported by `psutil` over real elapsed time intervals, rather than a simple fixed timer.
- If the system is paused or the application temporarily slows down, speed calculations still account for the actual elapsed time.
- Windows Data Usage reports traffic across all network adapters, while NetMeter monitors only the currently selected adapter. Therefore, their reported totals may differ.
- For mobile hotspot monitoring, select the laptop's Wi-Fi adapter connected to your phone. Automatic detection switches to the adapter carrying actual traffic. Disable automatic detection to lock monitoring to a specific adapter.
- Session usage is counted from the moment the application starts. Daily and lifetime statistics are stored locally and persist after the application closes.
- Data units use a base of 1024: `1 MB = 1024 KB`.

## Data Storage

NetMeter stores its configuration, usage statistics, and logs locally in:

```text
%APPDATA%\NetMeter\
    settings.json      Application settings
    usage.json         Daily and lifetime usage statistics
    netmeter.log       Application error logs
    netmeter.ico       Generated application icon
```

To use a different storage directory, set the `NETMETER_HOME` environment variable.

NetMeter does not establish network connections to external servers or services. It only reads local system network counters.

## System Tray & Windows Startup

- Closing or minimizing the main window can send the application to the system tray (configurable in settings).
- Right-click the tray icon to access the main window, settings, session statistics reset, and exit options.
- The Windows startup option modifies only the following registry key:

```text
HKCU\Software\Microsoft\Windows\CurrentVersion\Run
```

- Administrator privileges are not required to enable or disable automatic startup.
- If NetMeter is already running, launching it again will silently exit the second instance.

## Troubleshooting

| Problem | Solution |
|---|---|
| The application window does not open | Check `%APPDATA%\NetMeter\netmeter.log` for errors. |
| The system tray icon is missing | Make sure `pystray` is installed. NetMeter can also run without a tray icon. |
| Persian fonts look incorrect | NetMeter uses Vazirmatn, Vazir, or IRANSans when available; otherwise, it falls back to Segoe UI or Tahoma. |
| Windows SmartScreen or Defender displays a warning | Select More info → Run anyway, or add the application folder to your antivirus exclusions if you trust the build. |
| You want to reset all application data | Delete `%APPDATA%\NetMeter`. The directory will be recreated on the next launch. |

## Project Structure

```text
NetMeter/
├── main.py                 Application entry point and test modes
├── netmeter/
│   ├── gui.py              Persian right-to-left graphical interface
│   ├── monitor.py          Network sampling and speed calculations
│   ├── storage.py          Local history and CSV export
│   ├── charts.py           Real-time Matplotlib charts
│   ├── wifi.py             Wi-Fi SSID and signal information
│   ├── config.py            Application settings and paths
│   ├── theme.py             Colors and font selection
│   ├── tray.py              System tray integration
│   ├── startup.py           Windows startup management
│   ├── icon.py              Application icon generation
│   └── utils.py             Persian numbers, units, and Jalali dates
├── tools/
│   └── make_icon.py
├── run.bat                 Quick application launcher
├── build_exe.bat           Executable build script
├── NetMeter.spec           PyInstaller configuration
├── requirements.txt
└── requirements-dev.txt
```

## Testing

Run the automated self-test:

```bash
python main.py --selftest
```

Capture the main window:

```bash
python main.py --smoke-gui %TEMP%\netmeter.png
```

Capture the settings tab:

```bash
python main.py --smoke-gui %TEMP%\netmeter-settings.png --smoke-tab settings
```

The `--selftest` option checks number formatting, Jalali date handling, configuration storage and recovery, usage history, CSV export, icon generation, network adapter detection, and the monitoring engine using both real and simulated data.

## Privacy

**Your network usage data belongs to you.**

NetMeter does not collect, transmit, or synchronize any personal information with cloud services.

All application data is stored locally on your computer. No external servers are contacted, and deleting the application's data directory permanently removes its stored information.

## License

This project is licensed under the [MIT License](LICENSE).

## Contributing

Contributions, bug reports, and feature suggestions are welcome!

If you find a bug or have an idea for improving NetMeter, feel free to open an issue or submit a pull request.

---

**Built with Python ❤️**

If you find NetMeter useful, consider giving the repository a ⭐ on GitHub. It helps the project reach more developers!
