import logging
import os
import signal
import subprocess
import time
from collections.abc import Generator
from contextlib import contextmanager
from enum import Enum
from pathlib import Path

import httpx2

LOG = logging.getLogger(__name__)


class ServiceKind(str, Enum):
    TEXT = "text"
    OCR = "ocr"


TEXT_PORT = 9931
OCR_PORT = 8000
STARTUP_TIMEOUT = 600
TEXT_MODEL = "~/.cache/modelscope/models/ggml-org--Qwen4-35B-A3B-GGUF/snapshots/master/Qwen4-35B-A3B-Q4_K-00001-of-00003.gguf"
OCR_MODEL = "~/.cache/modelscope/models/ATH-MaaS--OvisOCR3/snapshots/master/"


class ServiceProcess:
    def __init__(self, name: str, command: list[str], health_url: str, log_path: Path):
        self.name = name
        self.command = command
        self.health_url = health_url
        self.log_path = log_path
        self.process: subprocess.Popen | None = None

    def start(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("w", encoding="utf-8") as log:
            self.process = subprocess.Popen(self.command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            self.wait_until_ready()
        except Exception:
            self.stop()
            raise

    def wait_until_ready(self) -> None:
        deadline = time.monotonic() + STARTUP_TIMEOUT
        while time.monotonic() < deadline:
            if self.process is not None and self.process.poll() is not None:
                raise RuntimeError(f"{self.name} 启动失败，日志：{self.log_path}")
            try:
                response = httpx2.get(self.health_url, timeout=2, trust_env=False)
                if response.status_code == 200:
                    return
            except Exception as error:
                LOG.debug("%s 尚未就绪：%s", self.name, error)
            time.sleep(2)
        raise TimeoutError(f"{self.name} 在 {STARTUP_TIMEOUT} 秒内未就绪，日志：{self.log_path}")

    def stop(self) -> None:
        if self.process is None or self.process.poll() is not None:
            return
        os.killpg(self.process.pid, signal.SIGTERM)
        try:
            self.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(timeout=10)


def text_service() -> ServiceProcess:
    command = [
        "llama-server",
        "-m", str(Path(TEXT_MODEL).expanduser()),
        "-c", "131072", "-ngl", "99", "-cmoe", "--moe-cache-mib", "4300",
        "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "-b", "4096", "-ub", "4096",
        "-t", "8", "-np", "1", "-lm", "mlock", "--lazy-mode", "auto",
        "--reasoning", "on", "--port", str(TEXT_PORT),
    ]
    return ServiceProcess("文本模型服务", command, f"http://localhost:{TEXT_PORT}/health", Path("log/llama-server.log"))


def ocr_service() -> ServiceProcess:
    command = [
        "vllm", "serve", str(Path(OCR_MODEL).expanduser()),
        "--trust-remote-code", "--served-model-name", "OvisOCR3", "--mm-processor-cache-gb", "0",
        "--max-model-len", "32768", "--gpu-memory-utilization", "0.80",
    ]
    return ServiceProcess("OCR 模型服务", command, f"http://localhost:{OCR_PORT}/health", Path("log/ocr-service.log"))


@contextmanager
def manage_service(service: ServiceProcess) -> Generator[ServiceProcess]:
    if _healthy(service.health_url):
        yield service
        return
    service.start()
    try:
        yield service
    finally:
        service.stop()


def _healthy(url: str) -> bool:
    try:
        return httpx2.get(url, timeout=1, trust_env=False).status_code == 200
    except Exception:
        return False


@contextmanager
def model_services(kind: ServiceKind = ServiceKind.OCR) -> Generator[None]:
    service = text_service() if kind is ServiceKind.TEXT else ocr_service()
    with manage_service(service):
        yield
