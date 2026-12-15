# Architecture diagram

`build_diagram.py` writes `architecture.html`, a 1200×1600 SVG (3:4 aspect ratio). Render it to `docs/architecture.png` at 2× (2400×3200):

```powershell
python docs/diagram/build_diagram.py
```

```powershell
& "C:\Program Files\Google\Chrome\Application\chrome.exe" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=2 --window-size=1200,1600 --screenshot="$PWD\docs\architecture.png" "file:///$($PWD -replace '\\','/')/docs/diagram/architecture.html"
```

Keep the 1200×1600 canvas when editing so the 3:4 ratio is preserved.
