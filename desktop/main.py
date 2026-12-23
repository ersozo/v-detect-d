# NOTE: keep module-level imports light.  With the "spawn" start method
# (Windows, macOS, frozen builds) every camera subprocess re-imports this
# module; Qt, qasync and the application state are imported only in the
# main process (inside main_loop / the __main__ block).
import sys
import os
import asyncio
import argparse

# Ensure python finds 'desktop' and 'backend'
base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, base_dir)
sys.path.insert(1, os.path.join(base_dir, "backend"))
from backend.version import VERSION


async def main_loop(fullscreen=False, main_logging=None):
    import logging
    from desktop.core.app_state import AppState

    log = logging.getLogger("vdetect")
    log.info("Starting V-Detect Application v%s", VERSION)
    if main_logging:
        log.info("Log file: %s", main_logging.log_file)
    try:
        AppState.init(main_logging)

        # Start backend components for enabled cameras
        for cam_id, cam_data in AppState.cameras.items():
            if cam_data.get("enabled", True):
                AppState.process_mgr.try_start_camera(cam_data)

        AppState.plc_mgr.set_event_queues(AppState.process_mgr.event_queues)
        
        plc_task = asyncio.create_task(AppState.plc_mgr.run())
    except Exception as e:
        log.critical("Failed to initialize backend components", exc_info=True)
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(None, "V-Detect", f"V-Detect başlatılamadı:\n\n{e}\n\n"
                             "Ayrıntılar log dosyasında.")
        return

    async def on_restart(cam_id):
        # The new process does not know that its alarm is still active
        if AppState.plc_mgr.get_alarm(cam_id):
            AppState.process_mgr.send_command(cam_id, {"cmd": "set_alarm", "active": True})

    health_task = asyncio.create_task(
        AppState.process_mgr.health_check_loop(on_restart=on_restart)
    )

    storage_task = asyncio.create_task(AppState.storage.run())

    from desktop.ui.main_window import MainWindow
    window = MainWindow()
    if fullscreen:
        window.showFullScreen()
    else:
        window.show()

    # Block the coroutine until window closes
    try:
        while window.isVisible():
            await asyncio.sleep(0.1)
    finally:
        # Graceful shutdown
        AppState.plc_mgr.stop()
        plc_task.cancel()
        health_task.cancel()
        storage_task.cancel()
        
        # Await tasks to ensure they are cleaned up
        try:
            await asyncio.gather(plc_task, health_task, storage_task, return_exceptions=True)
        except Exception:
            log.exception("Error while stopping background tasks")

        AppState.process_mgr.stop_all()
        AppState.event_store.close()


def log_uncaught_exceptions():
    """Errors in Qt slots and threads only reach stderr, which the windowed
    Windows build discards: write them to the log as well."""
    import logging
    import threading
    log = logging.getLogger("vdetect")

    def hook(exc_type, exc, tb):
        if not issubclass(exc_type, KeyboardInterrupt):
            log.critical("Uncaught exception", exc_info=(exc_type, exc, tb))

    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)


def acquire_single_instance(data_dir):
    """Lock *data_dir* for this process; None if another V-Detect uses it.

    Two instances would write the same PLC bits against each other and
    overwrite each other's settings.  Qt detects locks left by a crash.
    """
    from PySide6.QtCore import QLockFile
    lock = QLockFile(os.path.join(data_dir, "vdetect.lock"))
    lock.setStaleLockTime(0)  # never by age, only if the owner is gone
    if lock.tryLock(100) or lock.error() != QLockFile.LockFailedError:
        return lock  # locked, or locking is not possible here: don't block the start
    return None

if __name__ == "__main__":
    import multiprocessing
    # CRITICAL: This must be the very first thing called to stop infinite window loops in AppImages!
    multiprocessing.freeze_support()
    
    parser = argparse.ArgumentParser(description="V-Detect Control Panel")
    parser.add_argument("--fullscreen", action="store_true", help="Start in fullscreen mode")
    parser.add_argument("--install-autostart", action="store_true",
                        help="Start V-Detect full screen at login, then exit")
    parser.add_argument("--remove-autostart", action="store_true",
                        help="Remove the login autostart entry, then exit")
    parser.add_argument("--install-menu", action="store_true",
                        help="Linux: add V-Detect with its icon to the application menu, then exit")
    parser.add_argument("--remove-menu", action="store_true",
                        help="Linux: remove the application menu entry, then exit")
    args = parser.parse_args()

    if args.install_menu or args.remove_menu:
        from desktop import autostart
        try:
            if args.remove_menu:
                path = autostart.remove_menu()
                print(f"Menü kısayolu kaldırıldı: {path}" if path else "Menü kısayolu yok.")
            else:
                path, icon = autostart.install_menu()
                print(f"Menü kısayolu eklendi: {path}")
                print(f"İkon: {icon}" if icon else "Uyarı: ikon bulunamadı, menüde varsayılan ikon görünür.")
            sys.exit(0)
        except Exception as e:
            print(f"Menü kısayolu hatası: {e}")
            sys.exit(1)

    if args.install_autostart or args.remove_autostart:
        from desktop import autostart
        try:
            if args.remove_autostart:
                path = autostart.remove()
                msg = f"Otomatik başlatma kaldırıldı: {path}" if path else "Otomatik başlatma kaydı yok."
            else:
                msg = f"Otomatik başlatma eklendi: {autostart.install()}"
            code = 0
        except Exception as e:
            msg, code = f"Otomatik başlatma hatası: {e}", 1
        print(msg)
        if getattr(sys, "frozen", False) and sys.platform == "win32":
            # Windowed exe has no console: show the result in a message box
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, "V-Detect", 0x40 if code == 0 else 0x10)
        sys.exit(code)

    import qasync
    from PySide6.QtWidgets import QApplication

    # Redirect stdout/stderr for windowed mode to prevent NoneType attribute 'write' error
    if getattr(sys, 'frozen', False) and sys.platform == "win32":
        try:
            f = open(os.devnull, 'w')
            sys.stdout = f
            sys.stderr = f
        except:
            pass

    # Central logging: log file + log window (+ console in development).
    # Camera processes send their records to this process.
    from backend.config import DATA_DIR, LOGS_DIR
    from backend.logging_setup import setup_main_logging

    app = QApplication.instance() or QApplication(sys.argv)
    instance_lock = acquire_single_instance(DATA_DIR)
    if instance_lock is None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(None, "V-Detect", "V-Detect zaten çalışıyor.")
        sys.exit(1)

    main_logging = setup_main_logging(LOGS_DIR)
    log_uncaught_exceptions()

    # Wayland matches the window to vdetect.desktop (menu entry) by this name,
    # so the dock shows the V-Detect icon
    app.setDesktopFileName("vdetect")
    app.setQuitOnLastWindowClosed(False)
    
    # Run the qasync event loop integration
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    
    try:
        with loop:
            loop.run_until_complete(main_loop(fullscreen=args.fullscreen, main_logging=main_logging))
    finally:
        app.quit()
        main_logging.shutdown()
