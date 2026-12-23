"""System metrics helpers — CPU, memory, disk and GPU usage.

Requires the ``[metrics]`` extra. The dependency is imported lazily
so ``import tempest_fastapi_sdk`` keeps working when the extra is
not installed — :class:`MetricsUtils` methods raise
:class:`ImportError` on first call instead.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from dataclasses import dataclass, field
from functools import partial
from typing import Any, ClassVar, TypedDict

try:
    import psutil as _psutil
except ImportError:  # pragma: no cover - guarded by extras
    _psutil: Any = None  # type: ignore[no-redef]


def _require_psutil() -> Any:
    """Return the imported ``psutil`` module or raise a helpful error.

    Returns:
        Any: The ``psutil`` module.

    Raises:
        ImportError: When the ``[metrics]`` extra is not installed.
    """
    if _psutil is None:
        raise ImportError(
            "MetricsUtils requires the [metrics] extra. "
            "Install with `pip install tempest-fastapi-sdk[metrics]`."
        )
    return _psutil


logger = logging.getLogger(__name__)


class CPUMetricsDict(TypedDict):
    """Plain-dict form of :class:`CPUMetrics`, from :meth:`CPUMetrics.to_dict`.

    Attributes:
        percent (float): Aggregate CPU utilization (0-100).
        cores_logical (int): Logical core count (including SMT).
        cores_physical (int): Physical core count.
        load_average (tuple[float, float, float] | None): 1/5/15-minute
            load averages on POSIX; ``None`` on Windows.
    """

    percent: float
    cores_logical: int
    cores_physical: int
    load_average: tuple[float, float, float] | None


class MemoryMetricsDict(TypedDict):
    """Plain-dict form of :class:`MemoryMetrics`, from its ``to_dict``.

    Attributes:
        total_bytes (int): Total physical memory.
        used_bytes (int): Memory actively in use.
        available_bytes (int): Memory available for new allocations.
        percent (float): Used percentage (0-100).
    """

    total_bytes: int
    used_bytes: int
    available_bytes: int
    percent: float


class DiskMetricsDict(TypedDict):
    """Plain-dict form of :class:`DiskMetrics`, from :meth:`DiskMetrics.to_dict`.

    Attributes:
        path (str): The mount point inspected.
        total_bytes (int): Filesystem total capacity.
        used_bytes (int): Used bytes.
        free_bytes (int): Free bytes.
        percent (float): Used percentage (0-100).
    """

    path: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    percent: float


class GPUMetricsDict(TypedDict):
    """Plain-dict form of :class:`GPUMetrics`, from :meth:`GPUMetrics.to_dict`.

    Attributes:
        index (int): Device index (0-based).
        name (str): Device model name.
        memory_total_bytes (int): VRAM capacity.
        memory_used_bytes (int): VRAM in use.
        memory_free_bytes (int): VRAM free.
        utilization_percent (float): GPU utilization (0-100).
        temperature_celsius (float | None): Core temperature, when
            reported by the driver.
    """

    index: int
    name: str
    memory_total_bytes: int
    memory_used_bytes: int
    memory_free_bytes: int
    utilization_percent: float
    temperature_celsius: float | None


class SystemMetricsDict(TypedDict):
    """Nested-dict form of :class:`SystemMetrics`, from its ``to_dict``.

    Attributes:
        cpu (CPUMetricsDict): CPU usage block.
        memory (MemoryMetricsDict): RAM usage block.
        disks (list[DiskMetricsDict]): One entry per inspected path.
        gpus (list[GPUMetricsDict]): One entry per detected NVIDIA GPU.
    """

    cpu: CPUMetricsDict
    memory: MemoryMetricsDict
    disks: list[DiskMetricsDict]
    gpus: list[GPUMetricsDict]


class ProcessMetricsDict(TypedDict):
    """Plain-dict form of :class:`ProcessMetrics`, from its ``to_dict``.

    Attributes:
        pid (int): Process id.
        cpu_percent (float): CPU use since the previous reading; may pass 100.
        rss_bytes (int): Resident set size.
        vms_bytes (int): Virtual memory size.
        num_threads (int): Threads of the process.
        num_fds (int | None): Open file descriptors; ``None`` when the
            platform or the permissions do not give it.
    """

    pid: int
    cpu_percent: float
    rss_bytes: int
    vms_bytes: int
    num_threads: int
    num_fds: int | None


@dataclass(slots=True)
class ProcessMetrics:
    """Resource usage of one process.

    Attributes:
        pid (int): Process id.
        cpu_percent (float): CPU use since the previous reading of this
            process. It is per core, as in ``top``: a process busy on two
            cores reads about 200.
        rss_bytes (int): Resident set size.
        vms_bytes (int): Virtual memory size.
        num_threads (int): Threads of the process.
        num_fds (int | None): Open file descriptors (POSIX); ``None`` on
            Windows or when reading them is not permitted.
    """

    pid: int
    cpu_percent: float
    rss_bytes: int
    vms_bytes: int
    num_threads: int
    num_fds: int | None = None

    def to_dict(self) -> ProcessMetricsDict:
        """Return the metrics as a plain dict.

        Returns:
            ProcessMetricsDict: The dataclass fields.
        """
        return {
            "pid": self.pid,
            "cpu_percent": self.cpu_percent,
            "rss_bytes": self.rss_bytes,
            "vms_bytes": self.vms_bytes,
            "num_threads": self.num_threads,
            "num_fds": self.num_fds,
        }


def _open_process(pid: int) -> Any:
    """Return a ``psutil.Process`` with its CPU counter already primed.

    Args:
        pid (int): The process id.

    Returns:
        Any: The ``psutil.Process``; its next ``cpu_percent`` measures from
        now.
    """
    process = _require_psutil().Process(pid)
    process.cpu_percent(interval=None)
    return process


def _read_process(process: Any) -> ProcessMetrics:
    """Read one ``psutil.Process``.

    Args:
        process (Any): The ``psutil.Process``.

    Returns:
        ProcessMetrics: The reading; CPU is measured since the previous one
        on this same object.
    """
    with process.oneshot():
        memory = process.memory_info()
        cpu = float(process.cpu_percent(interval=None))
        threads = int(process.num_threads())
    num_fds: int | None = None
    with contextlib.suppress(AttributeError, _require_psutil().AccessDenied):
        num_fds = int(process.num_fds())
    return ProcessMetrics(
        pid=int(process.pid),
        cpu_percent=cpu,
        rss_bytes=int(memory.rss),
        vms_bytes=int(memory.vms),
        num_threads=threads,
        num_fds=num_fds,
    )


@dataclass(slots=True)
class CPUMetrics:
    """CPU usage snapshot.

    Attributes:
        percent (float): Aggregate CPU utilization (0-100).
        cores_logical (int): Logical core count (including SMT).
        cores_physical (int): Physical core count.
        load_average (tuple[float, float, float] | None): 1/5/15-minute
            load averages on POSIX; ``None`` on Windows.
    """

    percent: float
    cores_logical: int
    cores_physical: int
    load_average: tuple[float, float, float] | None = None

    def to_dict(self) -> CPUMetricsDict:
        """Return the metrics as a plain dict.

        Returns:
            CPUMetricsDict: The dataclass fields.
        """
        return {
            "percent": self.percent,
            "cores_logical": self.cores_logical,
            "cores_physical": self.cores_physical,
            "load_average": self.load_average,
        }


@dataclass(slots=True)
class MemoryMetrics:
    """RAM usage snapshot.

    Attributes:
        total_bytes (int): Total physical memory.
        used_bytes (int): Memory actively in use.
        available_bytes (int): Memory available for new allocations.
        percent (float): Used percentage (0-100).
    """

    total_bytes: int
    used_bytes: int
    available_bytes: int
    percent: float

    def to_dict(self) -> MemoryMetricsDict:
        """Return the metrics as a plain dict.

        Returns:
            MemoryMetricsDict: The dataclass fields.
        """
        return {
            "total_bytes": self.total_bytes,
            "used_bytes": self.used_bytes,
            "available_bytes": self.available_bytes,
            "percent": self.percent,
        }


@dataclass(slots=True)
class DiskMetrics:
    """Disk usage snapshot for a single mount point.

    Attributes:
        path (str): The mount point inspected.
        total_bytes (int): Filesystem total capacity.
        used_bytes (int): Used bytes.
        free_bytes (int): Free bytes.
        percent (float): Used percentage (0-100).
    """

    path: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    percent: float

    def to_dict(self) -> DiskMetricsDict:
        """Return the metrics as a plain dict.

        Returns:
            DiskMetricsDict: The dataclass fields.
        """
        return {
            "path": self.path,
            "total_bytes": self.total_bytes,
            "used_bytes": self.used_bytes,
            "free_bytes": self.free_bytes,
            "percent": self.percent,
        }


@dataclass(slots=True)
class GPUMetrics:
    """Single-GPU usage snapshot.

    Populated by :func:`pynvml` (NVIDIA only). Non-NVIDIA hosts get an
    empty list from :meth:`MetricsUtils.gpus`.

    Attributes:
        index (int): Device index (0-based).
        name (str): Device model name.
        memory_total_bytes (int): VRAM capacity.
        memory_used_bytes (int): VRAM in use.
        memory_free_bytes (int): VRAM free.
        utilization_percent (float): GPU utilization (0-100).
        temperature_celsius (float | None): Core temperature, when
            reported by the driver.
    """

    index: int
    name: str
    memory_total_bytes: int
    memory_used_bytes: int
    memory_free_bytes: int
    utilization_percent: float
    temperature_celsius: float | None = None

    def to_dict(self) -> GPUMetricsDict:
        """Return the metrics as a plain dict.

        Returns:
            GPUMetricsDict: The dataclass fields.
        """
        return {
            "index": self.index,
            "name": self.name,
            "memory_total_bytes": self.memory_total_bytes,
            "memory_used_bytes": self.memory_used_bytes,
            "memory_free_bytes": self.memory_free_bytes,
            "utilization_percent": self.utilization_percent,
            "temperature_celsius": self.temperature_celsius,
        }


@dataclass(slots=True)
class SystemMetrics:
    """Full machine snapshot returned by :meth:`MetricsUtils.snapshot`.

    Attributes:
        cpu (CPUMetrics): CPU usage block.
        memory (MemoryMetrics): RAM usage block.
        disks (list[DiskMetrics]): One entry per inspected path.
        gpus (list[GPUMetrics]): One entry per detected NVIDIA GPU.
    """

    cpu: CPUMetrics
    memory: MemoryMetrics
    disks: list[DiskMetrics] = field(default_factory=list)
    gpus: list[GPUMetrics] = field(default_factory=list)

    def to_dict(self) -> SystemMetricsDict:
        """Return the snapshot as a nested dict ready for JSON.

        Returns:
            SystemMetricsDict: ``cpu``/``memory``/``disks``/``gpus`` keys.
        """
        return {
            "cpu": self.cpu.to_dict(),
            "memory": self.memory.to_dict(),
            "disks": [d.to_dict() for d in self.disks],
            "gpus": [g.to_dict() for g in self.gpus],
        }


class MetricsUtils:
    """Aggregated CPU/RAM/disk/GPU readings for the current host.

    Built on top of :mod:`psutil` (always required by the ``[metrics]``
    extra) and ``pynvml`` (optional — NVIDIA GPU support degrades to
    an empty list when the library is missing or no NVIDIA device is
    present).

    Every method has a synchronous and an asynchronous variant. Sync
    methods call :mod:`psutil` directly (most calls are non-blocking
    or block briefly for sampling); async variants run the same code
    via :func:`asyncio.to_thread` so they never stall the event loop
    when a longer sampling ``interval`` is requested.

    Instantiation is unnecessary; every method is a classmethod. The only
    state kept between calls is one ``psutil.Process`` per PID read by
    :meth:`process`, which is what its ``cpu_percent`` is measured against.
    """

    _processes: ClassVar[dict[int, Any]] = {}

    @classmethod
    def process(cls, pid: int | None = None) -> ProcessMetrics:
        """Sample one process, without blocking.

        ``cpu_percent`` covers the time since the previous call for the same
        PID, so the **first** call for a PID returns ``0.0``. It is per core,
        as in ``top``, and passes 100 on a multi-core process.

        Args:
            pid (int | None): Process to read; ``None`` reads this one.

        Returns:
            ProcessMetrics: The reading.

        Raises:
            psutil.NoSuchProcess: When there is no process with that PID.
            psutil.AccessDenied: When the operating system refuses the read.
        """
        target = os.getpid() if pid is None else pid
        process = cls._processes.get(target)
        if process is None or not process.is_running():
            cls._processes.pop(target, None)
            process = cls._processes[target] = _open_process(target)
        return _read_process(process)

    @classmethod
    async def process_async(cls, pid: int | None = None) -> ProcessMetrics:
        """Asyncio-friendly wrapper around :meth:`process`.

        Args:
            pid (int | None): Process to read; ``None`` reads this one.

        Returns:
            ProcessMetrics: The reading.
        """
        return await asyncio.to_thread(cls.process, pid)

    @classmethod
    def cpu(cls, *, interval: float | None = 0.1) -> CPUMetrics:
        """Sample CPU usage.

        Args:
            interval (float | None): Sampling window in seconds. ``0`` or
                ``None`` returns the measure since the previous call without
                blocking (which is meaningless on first invocation).
                Defaults to a short blocking sample.

        Returns:
            CPUMetrics: The sampled metrics.
        """
        psutil = _require_psutil()
        percent = float(psutil.cpu_percent(interval=interval))
        logical = psutil.cpu_count(logical=True) or 0
        physical = psutil.cpu_count(logical=False) or 0
        load: tuple[float, float, float] | None
        try:
            la = psutil.getloadavg()
            load = (float(la[0]), float(la[1]), float(la[2]))
        except (AttributeError, OSError):
            load = None
        return CPUMetrics(
            percent=percent,
            cores_logical=int(logical),
            cores_physical=int(physical),
            load_average=load,
        )

    @classmethod
    async def cpu_async(cls, *, interval: float = 0.1) -> CPUMetrics:
        """Asyncio-friendly wrapper around :meth:`cpu`.

        Args:
            interval (float): Sampling window in seconds.

        Returns:
            CPUMetrics: The sampled metrics.
        """
        return await asyncio.to_thread(cls.cpu, interval=interval)

    @classmethod
    def memory(cls) -> MemoryMetrics:
        """Sample RAM usage.

        Returns:
            MemoryMetrics: The current memory snapshot.
        """
        vm = _require_psutil().virtual_memory()
        return MemoryMetrics(
            total_bytes=int(vm.total),
            used_bytes=int(vm.used),
            available_bytes=int(vm.available),
            percent=float(vm.percent),
        )

    @classmethod
    async def memory_async(cls) -> MemoryMetrics:
        """Asyncio-friendly wrapper around :meth:`memory`.

        Returns:
            MemoryMetrics: The current memory snapshot.
        """
        return await asyncio.to_thread(cls.memory)

    @classmethod
    def disk(cls, path: str = "/") -> DiskMetrics:
        """Sample disk usage for ``path``.

        Args:
            path (str): The filesystem path to inspect. Defaults to
                the root partition.

        Returns:
            DiskMetrics: The usage snapshot.

        Raises:
            FileNotFoundError: When ``path`` does not exist.
        """
        usage = _require_psutil().disk_usage(path)
        return DiskMetrics(
            path=path,
            total_bytes=int(usage.total),
            used_bytes=int(usage.used),
            free_bytes=int(usage.free),
            percent=float(usage.percent),
        )

    @classmethod
    async def disk_async(cls, path: str = "/") -> DiskMetrics:
        """Asyncio-friendly wrapper around :meth:`disk`.

        Same error semantics as the sync method — an unreadable path
        **raises**. That is the difference from calling
        ``disks_async([path])``, which logs and skips: on a metrics
        endpoint a skipped path answers ``200`` with the disk block simply
        absent, and a dashboard cannot tell a mount that vanished from a
        disk that was never asked for.

        Args:
            path (str): The filesystem path to inspect. Defaults to the
                root partition.

        Returns:
            DiskMetrics: The usage snapshot.

        Raises:
            FileNotFoundError: When ``path`` does not exist.
            PermissionError: When ``path`` cannot be read.
        """
        return await asyncio.to_thread(cls.disk, path)

    @classmethod
    def disks(
        cls,
        paths: list[str] | None = None,
        *,
        strict: bool = False,
    ) -> list[DiskMetrics]:
        """Sample usage for multiple disks.

        Args:
            paths (list[str] | None): Paths to inspect. ``None``
                defaults to ``["/"]``.
            strict (bool): When ``True``, the first unreadable path
                raises instead of being logged and skipped. Use it when a
                short list is worse than an error — a caller that asked
                for four mounts and got two has no way to learn which two
                are missing, or why.

        Returns:
            list[DiskMetrics]: One entry per resolvable path; paths that
            raise are logged and skipped unless ``strict``.

        Raises:
            FileNotFoundError: Under ``strict``, when a path is absent.
            PermissionError: Under ``strict``, when a path is unreadable.
        """
        targets = paths if paths is not None else ["/"]
        results: list[DiskMetrics] = []
        for path in targets:
            try:
                results.append(cls.disk(path))
            except (FileNotFoundError, PermissionError, OSError) as exc:
                if strict:
                    raise
                logger.warning("Disk metrics for %r failed: %s", path, exc)
        return results

    @classmethod
    async def disks_async(
        cls,
        paths: list[str] | None = None,
        *,
        strict: bool = False,
    ) -> list[DiskMetrics]:
        """Asyncio-friendly wrapper around :meth:`disks`.

        Args:
            paths (list[str] | None): Paths to inspect.
            strict (bool): Propagate the first failure instead of
                logging and skipping it.

        Returns:
            list[DiskMetrics]: The collected snapshots.

        Raises:
            FileNotFoundError: Under ``strict``, when a path is absent.
            PermissionError: Under ``strict``, when a path is unreadable.
        """
        return await asyncio.to_thread(partial(cls.disks, paths, strict=strict))

    @classmethod
    def gpus(cls) -> list[GPUMetrics]:
        """Sample NVIDIA GPU usage via ``pynvml`` when available.

        Returns an empty list (without raising) when:

        * ``pynvml`` is not installed,
        * the NVML library cannot be loaded (no NVIDIA driver, WSL
          without compute, etc.), or
        * no NVIDIA devices are present.

        Returns:
            list[GPUMetrics]: One entry per detected GPU.
        """
        try:
            import pynvml
        except ImportError:
            return []

        try:
            pynvml.nvmlInit()
        except Exception as exc:
            logger.debug("NVML init failed: %s", exc)
            return []

        gpus: list[GPUMetrics] = []
        try:
            count = pynvml.nvmlDeviceGetCount()
            for index in range(count):
                handle = pynvml.nvmlDeviceGetHandleByIndex(index)
                name_raw = pynvml.nvmlDeviceGetName(handle)
                name = (
                    name_raw.decode("utf-8")
                    if isinstance(name_raw, bytes)
                    else str(name_raw)
                )
                mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
                util = pynvml.nvmlDeviceGetUtilizationRates(handle)
                temperature: float | None
                try:
                    temperature = float(
                        pynvml.nvmlDeviceGetTemperature(
                            handle, pynvml.NVML_TEMPERATURE_GPU
                        )
                    )
                except Exception:
                    temperature = None
                gpus.append(
                    GPUMetrics(
                        index=index,
                        name=name,
                        memory_total_bytes=int(mem.total),
                        memory_used_bytes=int(mem.used),
                        memory_free_bytes=int(mem.free),
                        utilization_percent=float(util.gpu),
                        temperature_celsius=temperature,
                    )
                )
        except Exception as exc:
            logger.warning("NVML enumeration failed: %s", exc)
        finally:
            with contextlib.suppress(Exception):
                pynvml.nvmlShutdown()
        return gpus

    @classmethod
    async def gpus_async(cls) -> list[GPUMetrics]:
        """Asyncio-friendly wrapper around :meth:`gpus`.

        Returns:
            list[GPUMetrics]: One entry per detected GPU.
        """
        return await asyncio.to_thread(cls.gpus)

    @classmethod
    def snapshot(
        cls,
        *,
        disk_paths: list[str] | None = None,
        cpu_interval: float = 0.1,
    ) -> SystemMetrics:
        """Build a full :class:`SystemMetrics` snapshot.

        Args:
            disk_paths (list[str] | None): Disks to inspect.
            cpu_interval (float): CPU sampling window.

        Returns:
            SystemMetrics: The combined snapshot.
        """
        return SystemMetrics(
            cpu=cls.cpu(interval=cpu_interval),
            memory=cls.memory(),
            disks=cls.disks(disk_paths),
            gpus=cls.gpus(),
        )

    @classmethod
    async def snapshot_async(
        cls,
        *,
        disk_paths: list[str] | None = None,
        cpu_interval: float = 0.1,
    ) -> SystemMetrics:
        """Asyncio-friendly wrapper around :meth:`snapshot`.

        Runs every sub-collector concurrently via :func:`asyncio.gather`
        so the wall-clock cost is bounded by the slowest sample
        (typically CPU).

        Args:
            disk_paths (list[str] | None): Disks to inspect.
            cpu_interval (float): CPU sampling window.

        Returns:
            SystemMetrics: The combined snapshot.
        """
        cpu, memory, disks, gpus = await asyncio.gather(
            cls.cpu_async(interval=cpu_interval),
            cls.memory_async(),
            cls.disks_async(disk_paths),
            cls.gpus_async(),
        )
        return SystemMetrics(cpu=cpu, memory=memory, disks=disks, gpus=gpus)


__all__: list[str] = [
    "CPUMetrics",
    "DiskMetrics",
    "GPUMetrics",
    "MemoryMetrics",
    "MetricsUtils",
    "ProcessMetrics",
    "ProcessMetricsDict",
    "SystemMetrics",
]
