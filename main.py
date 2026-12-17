import sys

from PySide6.QtWidgets import QApplication

from mistake_book.window import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Akıllı Hata Defteri")
    app.setOrganizationName("AkilliHataDefteri")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
