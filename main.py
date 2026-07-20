from core import SettingsManager, GestureController, AudioDSP
from ui import AppGUI

def main():
    settings = SettingsManager()
    controller = GestureController(settings)
    dsp = AudioDSP(controller)
    app = AppGUI(dsp, settings)
    app.mainloop()

if __name__ == "__main__":
    main()