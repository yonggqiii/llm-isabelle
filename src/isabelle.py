# Copyright 2021-2026 Boris Shminke
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""
Utilities
==========

A collection of different useful functions.
"""  # noqa: D205, D400

import asyncio
import json
import re
import socketserver
import sys
import tempfile
from enum import Enum
from importlib.resources import files
from pathlib import Path
from uuid import uuid4
from loguru import logger
import subprocess

import os
from typing import List, Optional, Tuple
from isabelle_client.isabelle_client import IsabelleClient
from isabelle_client.data_models import IsabelleResponse, UseTheoriesResponse, Message

MS_WINDOWS = "win32"

ISABELLE_SERVER_INFO = None
ISABELLE_PROC = None
ISABELLE_CLIENT = None
ISABELL_SESSION = None


class IsabelleServerCommands(Enum):
    """Supported Isabelle server commands."""

    HELP = "help"
    USE_THEORIES = "use_theories"
    ECHO = "echo"


def init_isabelle(
    log_file: str = "logs/planner.log", name: str = "planner", port: int | None = None
):
    logger.trace(
        f"Initializing isabelle: log_file={log_file}, name={name}, port={port}"
    )
    global ISABELLE_SERVER_INFO, ISABELLE_PROC, ISABELLE_CLIENT, ISABELLE_SESSION
    logger.trace(f"Starting isabelle server...")
    server_info, proc = start_isabelle_server(
        name="planner", log_file="logs/planner.log"
    )
    logger.trace(f"server_info={server_info}, proc={proc}")
    ISABELLE_SERVER_INFO = server_info
    ISABELLE_PROC = proc
    logger.trace(f"Getting isabelle client...")
    isa = get_isabelle_client(server_info)
    responses = isa.session_start(session="HOL")
    session = responses[-1].response_body.session_id
    ISABELLE_CLIENT = isa
    ISABELLE_SESSION = session
    logger.trace(f"isabelle session={session}")


def build_theory(steps: str) -> str:
    return "theory Scratch imports Main\nbegin\n" + steps + "\nend"


def get_errors(responses: List[IsabelleResponse]) -> List[str]:
    return [
        j.message
        for i in responses
        if isinstance(i, UseTheoriesResponse)
        for j in i.response_body.errors
    ]


def get_earliest_error_line_no(responses: List[IsabelleResponse]) -> int:
    ls = [i for i in responses if isinstance(i, UseTheoriesResponse)]
    if not ls:
        raise ValueError(f"Reponses must have at least one error: {responses}")
    ls2 = [
        j.pos.line
        for i in ls
        for j in i.response_body.errors
        if j.pos is not None and j.pos.line is not None
    ]
    if not ls2:
        raise ValueError(f"Response errors must report line numbers: {ls}")
    return min(ls2)


def is_response_ok(responses: List[IsabelleResponse]) -> bool:
    final_summary = None
    for r in reversed(responses):
        # For now, assume that we only care about UseTheoriesResponses
        if isinstance(r, UseTheoriesResponse):
            final_summary = r.response_body
            if final_summary.ok:
                return True
            break
    return False


def run_theory(
    theory_text: str,
    timeout_s: int = 120,
) -> List[IsabelleResponse]:
    logger.trace("Running theory...")
    tmpdir = tempfile.TemporaryDirectory()
    logger.trace(f"Temporary directory={tmpdir.name}")
    logger.trace("Theory text:\n" + theory_text)
    try:
        p = os.path.join(tmpdir.name, "Scratch.thy")
        with open(p, "w", encoding="utf-8") as f:
            f.write(theory_text)
        return list(
            ISABELLE_CLIENT.use_theories(
                theories=["Scratch"],
                session_id=ISABELLE_SESSION,
                master_dir=tmpdir.name,
                watchdog_timeout=timeout_s,
            )
        )
    finally:
        tmpdir.cleanup()


def get_isabelle_client(server_info: str) -> IsabelleClient:
    """
    Get an instance of ``IsabelleClient`` from server info.

    >>> server_inf = 'server "test" = 127.0.0.1:10000 (password "pass")'
    >>> print(get_isabelle_client(server_inf).port)
    10000
    >>> get_isabelle_client("wrong")
    Traceback (most recent call last):
        ...
    ValueError: Unexpected server info: wrong

    :param server_info: a line returned by a server on start
    :returns: an Isabelle client
    :raises ValueError: if the server response is malformed
    """
    global ISABELLE_CLIENT
    match = re.compile(r"server \".*\" = (.*):(.*) \(password \"(.*)\"\)").match(
        server_info
    )
    if match is None:
        msg = f"Unexpected server info: {server_info}"
        raise ValueError(msg)
    address, port, password = match.groups()
    return IsabelleClient(address, int(port), password)


def start_isabelle_server(
    log_file: str | None = None,
    name: str | None = None,
    port: int | None = None,
) -> tuple[str, subprocess.Popen]:
    """
    Start Isabelle server.

    >>> import os
    >>> os.environ["PATH"] = "src/isabelle_client/resources:$PATH"
    >>> print(start_isabelle_server()[0])
    server "isabelle" = 127.0.0.1:9999 (password "test_password")
    <BLANKLINE>

    :param log_file: a log file for exceptional output of internal server and
        session operations
    :param name: explicit server name (default: isabelle)
    :param port: explicit server port
    :returns: a line of server info and server process
    """
    args = (
        "server"
        + (f" -L {log_file}" if log_file is not None else "")
        + (f" -p {port!s}" if port is not None else "")
        + (f" -n {name}" if name is not None else "")
    )
    # don't have windows, can't test.
    # if sys.platform == MS_WINDOWS:
    #     return start_isabelle_server_win32(args)  # pragma: no cover

    # Do it synchronously instead...
    logger.trace(["isabelle"] + args.split(" "))
    isabelle_server = subprocess.Popen(
        ["isabelle"] + args.split(" "), stdout=subprocess.PIPE
    )
    contents = isabelle_server.stdout.readline().decode("utf-8")
    return contents, isabelle_server


class BuggyDummyTCPHandler(socketserver.BaseRequestHandler):
    """A dummy handler to mock bugs in Isabelle server response."""

    def handle(self) -> None:
        """Return something weird."""
        self.request.recv(4096).decode("utf-8").split("\n")[1]
        self.request.sendall(b"5\n")
        self.request.sendall(b"# !!!")


class DummyTCPHandler(socketserver.BaseRequestHandler):
    """A dummy handler to mock Isabelle server."""

    def _mock_command_execution(self, command: str, arguments: str) -> None:
        filename = command
        if (
            command == IsabelleServerCommands.USE_THEORIES.value
            and (theory_name := json.loads(arguments)["theories"][0]) != "Mock"
        ):
            filename += f".{theory_name}"
        self.request.sendall(
            files("isabelle_client")
            .joinpath("resources")
            .joinpath("isabelle-responses")
            .joinpath(filename)
            .read_text()
            .encode()
        )

    def handle(self) -> None:
        """Return something similar to what Isabelle server does."""
        request = self.request.recv(4096).decode("utf-8").split("\n")[1]
        command = request.split(" ")[0]
        arguments = request[len(command) :]
        self.request.sendall(
            b'OK {"isabelle_id":"mock","isabelle_name":"Isabelle2024"}\n'
        )
        if command == IsabelleServerCommands.ECHO.value:
            self.request.sendall(f"OK {arguments[1:]}\n".encode())
        else:
            self._mock_command_execution(command, arguments)


class ReusableDummyTCPServer(socketserver.TCPServer):
    """Ignore TIME-WAIT during testing."""

    allow_reuse_address = True


def get_or_create_working_directory(working_directory: str | None) -> Path:
    """
    Get existing or create a randomly named directory.

    :param working_directory: directory name
    :returns: (possibly new) directory name
    """
    new_working_directory = (
        Path(working_directory)
        if working_directory is not None
        else Path(tempfile.mkdtemp()) / str(uuid4())
    )
    if not Path(new_working_directory).exists():
        Path(new_working_directory).mkdir()
    return new_working_directory


# Cross-runtime shutdown helper (works for multiprocessing.Process and subprocess.Popen)
def graceful_terminate() -> None:
    """
    Terminate an Isabelle server process robustly across runtimes.
    Tries terminate→wait(timeout)→join(timeout)→kill, ignoring errors.
    """
    logger.trace(f"stopping isabelle session {ISABELLE_SESSION}")
    ISABELLE_CLIENT.session_stop(ISABELLE_SESSION)
    logger.trace(f"isabelle server shutdown...")
    ISABELLE_CLIENT.shutdown()
    logger.trace(f"stopping isabelle process...")
    ISABELLE_PROC.kill()
    ISABELLE_PROC.wait()
    logger.trace(f"isabelle process stopped")
    # if proc is None:
    #     return
    # try:
    #     proc.terminate()
    #     # subprocess.Popen has .wait/.kill; multiprocessing.Process has .join/.kill (3.7+)
    #     if hasattr(proc, "wait"):
    #         try:
    #             proc.wait(timeout=timeout_s)
    #         except Exception:
    #             try:
    #                 if hasattr(proc, "kill"):
    #                     proc.kill()
    #                 proc.wait(timeout=timeout_s)
    #             except Exception:
    #                 pass
    #     elif hasattr(proc, "join"):
    #         try:
    #             proc.join(timeout=timeout_s)
    #         except Exception:
    #             pass
    #         try:
    #             if hasattr(proc, "kill") and getattr(proc, "is_alive", lambda: False)():
    #                 proc.kill()
    #         except Exception:
    #             pass
    # finally:
    #     # Make sure transports/pipes are closed before the loop is closed
    #     try:
    #         loop = asyncio.get_event_loop()
    #         if not loop.is_closed():
    #             loop.call_soon_threadsafe(lambda: None)
    #     except RuntimeError:
    #         pass
