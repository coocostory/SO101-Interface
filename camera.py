"""Local macOS camera helpers. Select the wrist camera by its exact UID."""
import argparse
import asyncio
from contextlib import aclosing, suppress
import json
import os
import platform
import struct
import subprocess
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path

SOURCE = Path(__file__).resolve().with_name("Capture.swift")
PLIST = SOURCE.parent / "macOS" / "Capture.plist"
BINARY = SOURCE.parent / ".local" / "Capture"
HEADER = struct.Struct("!IQ")
FRAME_TIMEOUT = 15
MAX_AGE = 0.25


class CameraError(RuntimeError):
    pass


def wrist_uid() -> str:
    uid = os.environ.get("SO101_CAMERA_UID", "").strip()
    if not uid:
        raise CameraError("Set SO101_CAMERA_UID to the wrist camera ID from python3 camera.py --list.")
    return uid


class JPEG(bytes):
    """Capture presentation time in Python's monotonic clock domain."""
    captured_at: float


def _compile():
    if BINARY.is_file() and BINARY.stat().st_mtime_ns >= max(
            SOURCE.stat().st_mtime_ns, PLIST.stat().st_mtime_ns):
        return
    BINARY.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BINARY.parent) as tmp:
        output = Path(tmp) / "Capture"
        try:
            subprocess.run([
                "/usr/bin/swiftc", "-O", "-target", platform.machine() + "-apple-macosx13.0",
                SOURCE, "-Xlinker", "-sectcreate", "-Xlinker", "__TEXT",
                "-Xlinker", "__info_plist", "-Xlinker", PLIST, "-o", output,
            ], check=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            raise CameraError("Camera build failed. Check the Xcode Command Line Tools.") from exc
        output.replace(BINARY)


async def devices() -> list[dict[str, str]]:
    """Discover video inputs without opening a capture session or requiring a UID."""
    await asyncio.to_thread(_compile)
    proc = await asyncio.create_subprocess_exec(
        BINARY, "--list", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), 8)
    except TimeoutError as exc:
        raise CameraError("Camera discovery timed out.") from exc
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.communicate()
    if proc.returncode:
        raise CameraError("Camera discovery failed. Check macOS camera access.")
    try:
        return json.loads(output)
    except ValueError as exc:
        raise CameraError("Camera discovery returned invalid JSON.") from exc


async def _next_frame(reader: asyncio.StreamReader) -> bytes:
    # Includes time spent draining delayed frames if the consumer fell behind.
    try:
        async with asyncio.timeout(FRAME_TIMEOUT):
            while True:
                size, micros = HEADER.unpack(await reader.readexactly(HEADER.size))
                if not 4 <= size <= 8_000_000:
                    raise CameraError("Invalid camera frame length.")
                data = await reader.readexactly(size)
                if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
                    raise CameraError("Incomplete JPEG frame.")
                # macOS Python and AVFoundation share the mach_absolute_time clock.
                age = time.monotonic() - micros / 1_000_000
                if 0 <= age <= MAX_AGE:
                    image = JPEG(data)
                    image.captured_at = micros / 1_000_000
                    return image
    except TimeoutError as exc:
        raise CameraError("No fresh image. Check the camera connection and lighting.") from exc


async def frames() -> AsyncIterator[bytes]:
    """Yield fresh JPEGs. Use contextlib.aclosing when breaking out of an async loop."""
    uid = wrist_uid()
    await asyncio.to_thread(_compile)
    async with aclosing(capture(BINARY, "--wrist", uid)) as stream:
        async for frame in stream:
            yield frame


async def capture(*args, disconnected="Wrist camera disconnected.") -> AsyncIterator[bytes]:
    """Read a framed AVFoundation helper and kill it on disconnect."""
    process = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        while True:
            yield await _next_frame(process.stdout)
    except asyncio.IncompleteReadError as exc:
        errors = (await process.stderr.read()).decode(errors="replace")
        message = next((line.removeprefix("CAMERA: ") for line in errors.splitlines()
                        if line.startswith("CAMERA: ")), disconnected)
        raise CameraError(message) from exc
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        # Drain any partial frame so a paused asyncio pipe cannot block wait().
        await process.communicate()


def main(argv=None):
    parser = argparse.ArgumentParser(description="List local macOS video inputs without streaming.")
    parser.add_argument("--list", action="store_true", required=True, help="Print device IDs as JSON.")
    parser.parse_args(argv)
    try:
        print(json.dumps(asyncio.run(devices()), indent=2, ensure_ascii=False))
    except (CameraError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
