# PixelLED Studio Pro (Python)

    pip install -r requirements.txt
    python pixelled_studio.py

Build the Windows EXE (on Windows):

    pip install pyinstaller
    pyinstaller --noconfirm --onefile --windowed --name PixelLEDStudioPro pixelled_studio.py

SWF export needs FFmpeg on PATH.

The built-in .led layout is experimental and not verified on any controller.
For playback, export AVI, import it into LEDEdit and generate the .led there.
