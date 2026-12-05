# LANShare - LAN-Based File Transfer (Assignment 02)

Python + PySide6 + sockets. Do PCs ke beech Ethernet cable se file/folder transfer, bina USB aur bina internet ke.

## Run
    pip install -r requirements.txt
    python app.py
(Dono PCs par chalayein.)

## Use
1. Dono PCs ko LAN cable se connect karein (direct cable par Windows khud 169.254.x.x IP de deta hai, koi IP configuration nahi chahiye).
2. PC-B: **Receiver** tab -> save folder chunein -> **Start Receiver**.
3. PC-A: **Sender** tab -> Add Files / Add Folder -> **Scan for PCs** -> receiver select -> **Start Transfer**.
   (Scan na kare to Receiver tab par dikhaya gaya IP manually likh dein.)
4. Real-time progress, speed, History tab mein log.

## EXE banana
`build_exe.bat` chalayein -> `dist\LANShare.exe`

## Firewall
Pehli baar Windows Firewall popup aaye to **Allow** karein (TCP 50505, UDP 50506), warna scan/connect fail hoga.

## Features
- File + folder (subfolders ke sath) transfer, multi-file
- Auto-discover PCs (UDP broadcast) + manual IP
- Real-time progress bar aur speed
- Error handling: connection fail, cancel, disk space, size mismatch, unsafe path rejection
- Bonus: ZIP compress & send, transfer history log, auto-discovery

## Files
- core.py - networking engine (sockets, protocol, discovery)
- app.py - GUI (Sender / Receiver / History)

## Experiments (report ke liye)
Large folder, alag-alag file sizes par speed, multi-file transfer, bina IP config ke (direct cable).
