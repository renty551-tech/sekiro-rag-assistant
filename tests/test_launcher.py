from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import start_sekiro_project


class LauncherTests(unittest.TestCase):
    def test_main_launches_ui_through_the_windows_url_handler(self) -> None:
        settings = SimpleNamespace(
            api_host="127.0.0.1",
            api_port=8088,
            dify_base_url="http://localhost",
        )
        response = Mock()
        response.json.return_value = {"status": "ok"}
        powershell = Path(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe")

        with (
            patch.object(start_sekiro_project.Settings, "from_env", return_value=settings),
            patch.object(start_sekiro_project, "ensure_dify"),
            patch.object(start_sekiro_project, "ensure_ollama"),
            patch.object(start_sekiro_project, "ensure_api"),
            patch.object(start_sekiro_project.httpx, "get", return_value=response),
            patch.object(start_sekiro_project, "POWERSHELL", powershell, create=True),
            patch.object(start_sekiro_project, "launcher_log", create=True),
            patch.object(start_sekiro_project.subprocess, "Popen") as popen,
            patch.object(sys, "argv", ["start_sekiro_project.py"]),
        ):
            start_sekiro_project.main()

        popen.assert_called_once()
        self.assertEqual(
            popen.call_args.args[0],
            [
                str(powershell),
                "-NoProfile",
                "-WindowStyle",
                "Hidden",
                "-Command",
                "Start-Process -FilePath 'http://127.0.0.1:8088/docs'",
            ],
        )


if __name__ == "__main__":
    unittest.main()
