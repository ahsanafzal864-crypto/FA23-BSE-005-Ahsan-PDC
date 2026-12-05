<div align="center">

# LANShare - LAN-Based File Transfer Software
### Assignment 02

**Muhammad Ahsan** (FA23-BSE-005) &nbsp;|&nbsp; **Muhammad Mueen** (FA23-BSE-028)

</div>

---

## 1. Introduction
LANShare is a lightweight Python desktop application that transfers files and folders directly between two PCs over a LAN (Ethernet) cable. No USB drive and no internet connection is needed. One PC works as the **Sender** and the other as the **Receiver**.

## 2. Features
- File and folder transfer (subfolders included), multiple files at once
- Auto-discovery of connected PCs (UDP broadcast) plus manual IP option
- Real-time progress bar and transfer speed
- Error handling (connection failure, cancel, low disk space, size mismatch, unsafe paths)
- Bonus: ZIP compress and send, transfer history log

## 3. Technologies Used
| Part | Technology |
|------|-----------|
| Language | Python |
| GUI | PySide6 |
| Networking | Socket programming (TCP for transfer, UDP for discovery) |
| File handling | os, shutil, zipfile |
| EXE build | PyInstaller |

## 4. How It Works
1. The Receiver opens port 50505 and waits for a connection.
2. The Sender connects and sends a header (file names, paths, sizes).
3. The Sender streams the data in 1 MB chunks.
4. The Receiver saves the files and checks each file size at the end.

## 5. Installation and Run
```
pip install -r requirements.txt
python app.py
```
Run the app on both PCs.

1. Connect both PCs with a LAN cable.
2. **Receiver PC:** open the Receiver tab, choose a save folder, click **Start Receiver**.
3. **Sender PC:** open the Sender tab, add files/folders, click **Scan for PCs** (or type the receiver IP), then **Start Transfer**.
4. If Windows Firewall asks, click **Allow** (TCP 50505, UDP 50506).

To build an EXE run `build_exe.bat`, the output is `dist\LANShare.exe`.

## 6. Screenshots

### Sender Screen
![Sender Screen](https://github.com/ahsanafzal864-crypto/FA23-BSE-005-Ahsan-PDC/blob/main/LanShare/Images/Sender.png?raw=true)

### Receiver Screen
![Receiver Screen](https://github.com/ahsanafzal864-crypto/FA23-BSE-005-Ahsan-PDC/blob/main/LanShare/Images/Receicer.png?raw=true)

### Transfer in Progress (speed and progress bar)
![Transfer Progress](https://github.com/ahsanafzal864-crypto/FA23-BSE-005-Ahsan-PDC/blob/main/LanShare/Images/process.png?raw=true)

### Transfer History
![History](https://github.com/ahsanafzal864-crypto/FA23-BSE-005-Ahsan-PDC/blob/main/LanShare/Images/history.png?raw=true)

## 7. Experiments and Results
| Experiment | Files | Total Size | Time | Average Speed |
|-----------|-------|-----------|------|---------------|
| Large folder | 20 | 190.73 MB | 0.19 s | 1023.00 MB/s |
| Single large file | 1 | 190.73 MB | 0.20 s | 939.19 MB/s |
| Many small files | 1000 | 9.77 MB | 0.90 s | 10.87 MB/s |

## 8. Project Files
- `app.py` - GUI (Sender / Receiver / History)
- `core.py` - networking engine (sockets, protocol, discovery)
- `requirements.txt` - dependencies
- `build_exe.bat` - builds the EXE

## 9. Conclusion
LANShare provides a simple, fast, plug-and-play way to move files and folders between two computers using only a LAN cable.
