import os
import sys

# Add root folder to sys.path so we can natively import `backend` modules
base_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, base_dir)
sys.path.insert(1, os.path.join(base_dir, "backend"))


class AppState:
    """Global application state.

    Created lazily by :meth:`init` (not at import time) so that importing
    this module never opens the database, loads config or imports the heavy
    backend.  This matters on Windows/macOS where every camera subprocess is
    started with *spawn* and re-imports the main module.
    """

    process_mgr = None
    plc_mgr = None
    event_store = None
    storage = None  # backend.storage.StorageGuard
    cameras: dict = {}
    plc_config: dict = {}
    logging = None  # backend.logging_setup.MainLogging (log file, buffer, queue)
    _initialized = False

    @classmethod
    def init(cls, main_logging=None) -> None:
        if cls._initialized:
            return
        import backend.config as cfg
        from backend.event_store import EventStore
        from backend.plc_manager import PLCManager
        from backend.process_manager import ProcessManager
        from backend.storage import StorageGuard

        cls.logging = main_logging
        cls.process_mgr = ProcessManager(
            img_path=cfg.CAPTURES_DIR,
            log_queue=main_logging.queue if main_logging else None,
        )
        cls.plc_mgr = PLCManager()
        cls.event_store = EventStore(cfg.EVENTS_DB_PATH)
        cls.storage = StorageGuard(cfg.CAPTURES_DIR, cfg.load_settings(), cls.process_mgr.send_command,
                                   lambda: list(cls.process_mgr.processes))
        cls.cameras = cfg.load_cameras()
        cls.plc_config = cfg.load_plc_config()

        cls.plc_mgr.set_config(cls.plc_config)
        cls.plc_mgr.set_cameras(cls.cameras)
        cls.plc_mgr.set_event_store(cls.event_store)
        cls.plc_mgr.set_command_sender(cls.process_mgr.send_command)
        cls._initialized = True
