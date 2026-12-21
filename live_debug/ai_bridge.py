"""Localhost HTTP + MCP JSON-RPC bridge, tool schema registry, and AI prompt builder (#23)."""

from __future__ import annotations

from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import threading
import time
from typing import Any, Callable

AI_BRIDGE_DEFAULT_PORT = 8770
MCP_PROTOCOL_VERSION = "2024-11-05"

AI_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "ld_get_state",
        "aliases": ("state", "get_state"),
        "permission": "read",
        "description": (
            "获取 LiveDebug 当前完整状态：探针连接、采样状态、已加载 ELF/SVD/工程路径、"
            "打开的工作区窗口、在观变量、AI 写入锁状态以及信号注入/外部神经网络绑定状态。"
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ld_search_symbols",
        "aliases": ("search_symbols", "symbols"),
        "permission": "read",
        "description": (
            "模糊检索 .elf 中的全局变量、结构体、多级指针与数组符号，并返回内存地址、数据类型及 "
            "DWARF 源码定义位置 (decl_file, decl_line)。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "关键字过滤，空字符串返回前 limit 个符号"},
                "limit": {"type": "integer", "default": 40, "minimum": 1, "maximum": 200},
                "expand": {"type": "boolean", "default": False, "description": "是否同时展开匹配结构体第一层子成员"},
            },
        },
    },
    {
        "name": "ld_get_code_location",
        "aliases": ("code_location",),
        "permission": "read",
        "description": "根据 Flash 指令地址解析所属函数名与 DWARF .debug_line 源文件行号。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "addr": {"type": ["integer", "string"], "description": "十进制或 0x 十六进制地址"},
            },
            "required": ["addr"],
        },
    },
    {
        "name": "ld_read_snapshot",
        "aliases": ("read_snapshot", "read_vars"),
        "permission": "read",
        "description": "读取在观变量或指定符号的最新数值、枚举/多进制文本和地址信息。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选变量名列表（含结构体子路径如 pid.Kp）；省略则返回全部已监视变量",
                },
            },
        },
    },
    {
        "name": "ld_analyze_wave",
        "aliases": ("analyze_wave",),
        "permission": "read",
        "description": (
            "分析指定变量在最近时间窗内的波形统计特征（min/max/mean/rms/vpp/斜率）及 FFT 主频峰值，"
            "可用于评估 LQR/神经网络输入输出收敛性与共振。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "vars": {"type": "array", "items": {"type": "string"}, "description": "要分析的变量名列表"},
                "window_s": {"type": "number", "default": 5.0, "minimum": 0.05},
                "fft_top_k": {"type": "integer", "default": 5, "minimum": 0, "maximum": 20},
                "points": {"type": "integer", "default": 0, "minimum": 0, "maximum": 256, "description": ">0 时附带等距降采样样本"},
            },
        },
    },
    {
        "name": "ld_read_svd",
        "aliases": ("read_svd",),
        "permission": "read",
        "description": (
            "读取已加载 CMSIS-SVD 外设寄存器数值并按位域/枚举解码含义；"
            "默认自动跳过带 readAction 读清零/FIFO 副作用寄存器。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "peripheral": {"type": "string", "description": "外设名称（如 TIM1 / USART1 / RCC）；为空则返回外设目录"},
                "registers": {"type": "array", "items": {"type": "string"}, "description": "可选指定寄存器名过滤"},
                "include_side_effect": {"type": "boolean", "default": False, "description": "是否包含读副作用寄存器"},
            },
        },
    },
    {
        "name": "ld_diagnose_fault",
        "aliases": ("diagnose_fault",),
        "permission": "read",
        "description": "执行 Cortex-M HardFault 一键诊断（CFSR/HFSR/MMFAR/BFAR + MSP/PSP 栈帧与 DWARF 源码行）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mock_scenario": {"type": "string", "default": "", "description": "Mock 模式下可传入故障演示场景"},
            },
        },
    },
    {
        "name": "ld_read_rtt",
        "aliases": ("read_rtt",),
        "permission": "read",
        "description": "读取工作区 RTT 终端窗口最新上行日志及流解码速率。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lines": {"type": "integer", "default": 80, "minimum": 1, "maximum": 500},
                "win_id": {"type": "string", "default": "", "description": "可选指定 RTT 子窗口 ID"},
            },
        },
    },
    {
        "name": "ld_manage_window",
        "aliases": ("manage_window", "window"),
        "permission": "ui",
        "description": "控制工作区多窗口布局：新建、聚焦、最小化、还原、平铺分屏或关闭子窗口。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["spawn", "focus", "close", "minimize", "restore", "tile"],
                },
                "kind": {
                    "type": "string",
                    "enum": ["wave", "pose", "xy", "fft", "svd", "mem", "rtt"],
                    "description": "spawn 时窗口类型",
                },
                "win_id": {"type": "string", "description": "目标窗口 ID（如 pose-1 / wave-1）"},
                "snap_zone": {"type": "string", "description": "可选分屏区域: full/left/right/top_left/top_right/bottom_left/bottom_right"},
                "tile_mode": {"type": "string", "enum": ["grid", "side", "stack"], "default": "grid"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "ld_manage_watch",
        "aliases": ("manage_watch", "watch"),
        "permission": "ui",
        "description": "添加或移除变量观测，展开 HUD 胶囊中的结构体/多级指针成员，或切换显示进制（Hex/Q15/Dec 等）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "remove", "expand", "set_format", "clear_samples"]},
                "names": {"type": "array", "items": {"type": "string"}},
                "fmt": {"type": "string", "description": "set_format 时的显示格式: auto/dec/hex/bin/ascii/q15/q24/q31"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "ld_bind_plots",
        "aliases": ("bind_plots",),
        "permission": "ui",
        "description": "将变量绑定到波形子图（1–4图）、开启 0–1 归一化、配置 XY 相图 X/Y 轴或添加到 FFT 频谱。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "enum": ["wave", "xy", "fft"], "default": "wave"},
                "win_id": {"type": "string", "default": ""},
                "var": {"type": "string"},
                "subplot": {"type": "integer", "minimum": 0, "maximum": 3},
                "subplot_count": {"type": "integer", "minimum": 1, "maximum": 4},
                "normalize": {"type": "boolean"},
                "win_secs": {"type": "number", "minimum": 0.1},
                "x_var": {"type": "string"},
                "y_var": {"type": "string"},
            },
        },
    },
    {
        "name": "ld_bind_pose",
        "aliases": ("bind_pose",),
        "permission": "ui",
        "description": (
            "在 3D 姿态窗口新建或选择第 N 个 3D 物体，设置几何形状或加载 .3mf/.stl 模型，"
            "并绑定四元数/欧拉角/矩阵/空间位移 (px,py,pz) 与视角跟随。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "win_id": {"type": "string", "default": ""},
                "object_idx": {"type": "integer", "default": 0, "minimum": 0, "maximum": 9},
                "add_object": {"type": "boolean", "default": False, "description": "True 时直接新增一个 3D 物体再绑定"},
                "shape": {"type": "string", "enum": ["正方体", "球", "无", "文件", "cube", "sphere"]},
                "model_path": {"type": "string", "description": ".3mf 或 .stl 模型路径"},
                "mode": {"type": "string", "description": "四元数/欧拉角模式: q1/q4/e1/e3/r9/m4 或界面中文模式名"},
                "bindings": {
                    "type": "object",
                    "description": "键为 q_single/q_w/q_x/q_y/q_z/e_single/e_roll/e_pitch/e_yaw/r9/m4/pos_x/pos_y/pos_z",
                },
                "follow": {"type": "boolean", "description": "是否让相机视角跟随此物体"},
                "trail": {"type": "boolean", "description": "是否开启 3D 历史轨迹"},
            },
        },
    },
    {
        "name": "ld_batch",
        "aliases": ("batch",),
        "permission": "ui",
        "description": "按顺序原子批量执行多条 LiveDebug 工具指令（任意 write 指令仍受写权限开关保护）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "commands": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string"},
                            "args": {"type": "object"},
                        },
                        "required": ["command"],
                    },
                },
            },
            "required": ["commands"],
        },
    },
    {
        "name": "ld_write_vars",
        "aliases": ("write_vars", "write"),
        "permission": "write",
        "description": "安全写回一个或多个目标变量的值（支持标量、向量、Hex/Enum 及位域 RMW；受写入开关保护）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "writes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "value": {"description": "标量数字/字符串，或数组元素列表"},
                        },
                        "required": ["name", "value"],
                    },
                },
            },
            "required": ["writes"],
        },
    },
    {
        "name": "ld_inject_signal",
        "aliases": ("inject_signal", "inject"),
        "permission": "shadow_or_write",
        "description": (
            "启动、更新或移除 LiveDebug 内置信号注入/NumPy 闭环引擎："
            "支持 sine/square/triangle/step/chirp/const 波形发生器，以及 lqr / expr / mlp (JSON/NPZ 权重)。"
            "mode='shadow' 只输出虚拟曲线 ai.* 对比，mode='write' 会按 [min,max] 硬限幅写入 MCU RAM（需解锁写入）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["set", "remove", "list"], "default": "set"},
                "id": {"type": "string", "default": "sig0"},
                "kind": {"type": "string", "enum": ["sine", "square", "triangle", "step", "chirp", "const", "lqr", "expr", "mlp"], "default": "sine"},
                "inputs": {"type": "array", "items": {"type": "string"}, "description": "lqr/expr/mlp 的状态输入变量名"},
                "outputs": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "target": {"type": "string", "description": "目标 MCU 变量名（shadow 模式可留空）"},
                            "virtual_name": {"type": "string", "description": "可选自定义虚拟波形名（默认 ai.<id>.out0）"},
                            "min": {"type": "number"},
                            "max": {"type": "number"},
                        },
                    },
                },
                "params": {"type": "object", "description": "如 amp/freq/offset/K/ref/expr/layers/model_path"},
                "mode": {"type": "string", "enum": ["shadow", "write"], "default": "shadow"},
                "auto_plot": {"type": "boolean", "default": True, "description": "自动将虚拟通道加入波形显示"},
            },
        },
    },
    {
        "name": "ld_bind_external_policy",
        "aliases": ("bind_policy", "bind_external_policy"),
        "permission": "shadow_or_write",
        "description": (
            "为外部 PyTorch / ONNX / Python 控制器脚本注册输入输出绑定与安全看门狗；"
            "外部脚本随后循环调用 POST /controller/step 单次往返完成「写入输出 + 读回最新输入」。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["register", "remove", "list"], "default": "register"},
                "id": {"type": "string", "default": "nn0"},
                "inputs": {"type": "array", "items": {"type": "string"}, "description": "喂给神经网络的状态输入变量名"},
                "outputs": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "target": {"type": "string"},
                            "virtual_name": {"type": "string", "description": "默认 nn.<id>.out0"},
                            "min": {"type": "number"},
                            "max": {"type": "number"},
                        },
                    },
                },
                "mode": {"type": "string", "enum": ["shadow", "write"], "default": "shadow"},
                "watchdog_ms": {"type": "integer", "default": 500, "minimum": 50, "maximum": 10000},
                "auto_plot": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "ld_emergency_stop",
        "aliases": ("emergency_stop", "estop"),
        "permission": "emergency",
        "description": "一键急停：立即停止全部信号注入并降级外部神经网络写入为影子模式，同时锁定 AI 写入开关（永远放行）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ld_probe_control",
        "aliases": ("probe_control",),
        "permission": "mixed_probe",
        "description": (
            "控制采集与探针：start/stop 采样默认可用；"
            "pause/resume/reset_run/reset_halt/rtt_send/rtt_start/rtt_stop 修改目标运行态需解锁 AI 写入。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["start_polling", "stop_polling", "pause", "resume", "reset_run", "reset_halt", "rtt_send", "rtt_start", "rtt_stop"],
                },
                "rtt_cmd": {"type": "string", "description": "rtt_send 时的下行文本命令"},
                "win_id": {"type": "string", "default": ""},
            },
            "required": ["action"],
        },
    },
]

_TOOL_ALIAS_MAP: dict[str, str] = {}
for _spec in AI_TOOL_SPECS:
    _TOOL_ALIAS_MAP[_spec["name"]] = _spec["name"]
    for _al in _spec.get("aliases", ()):
        _TOOL_ALIAS_MAP[str(_al)] = _spec["name"]


def canonical_tool_name(name: str) -> str:
    nm = str(name or "").strip()
    return _TOOL_ALIAS_MAP.get(nm, nm)


def build_schema_payload(port: int = AI_BRIDGE_DEFAULT_PORT) -> dict[str, Any]:
    """Return full machine-readable schema returned by ``GET /schema``."""
    return {
        "name": "LiveDebug AI Bridge",
        "protocol": "MCP + HTTP/JSON",
        "listen": f"http://127.0.0.1:{int(port)}",
        "endpoints": {
            "schema": "GET /schema",
            "state": "GET /state",
            "command": "POST /command  {\"command\": \"ld_get_state\", \"args\": {}}",
            "controller_step": "POST /controller/step  {\"id\": \"nn0\", \"outputs\": [...]}",
            "mcp": "POST /mcp  (JSON-RPC 2.0 Streamable-HTTP)",
        },
        "tools": [
            {
                "name": spec["name"],
                "aliases": list(spec.get("aliases", ())),
                "permission": spec["permission"],
                "description": spec["description"],
                "inputSchema": spec["inputSchema"],
            }
            for spec in AI_TOOL_SPECS
        ],
    }


def build_mcp_config_snippet(port: int = AI_BRIDGE_DEFAULT_PORT, python_exe: str | None = None) -> str:
    """Return copyable JSON snippet for Antigravity / Cursor / Claude / Codex MCP settings."""
    py = python_exe or sys.executable or "python"
    cfg = {
        "mcpServers": {
            "live-debug": {
                "command": py,
                "args": ["-m", "live_debug.mcp", "--url", f"http://127.0.0.1:{int(port)}"],
            }
        }
    }
    return json.dumps(cfg, ensure_ascii=False, indent=2)


def build_ai_system_prompt(state: dict[str, Any] | None = None, port: int = AI_BRIDGE_DEFAULT_PORT) -> str:
    """Generate a tailored AI system prompt embedding active ELF/device/watch context & rules."""
    st = state or {}
    dev = st.get("device") or "STM32F407IG"
    elf = st.get("elf") or "（尚未加载 ELF）"
    probe = st.get("probe") or "（未连接探针）"
    svd = st.get("svd") or "（未加载 SVD）"
    watches = st.get("watch") or []
    w_names = ", ".join(str(w.get("name", "")) for w in watches[:10]) or "（空）"
    w_locked = "已解锁实写" if st.get("write_unlocked") else "只读保护中（write_unlocked=False）"
    tool_names = " / ".join(s["name"] for s in AI_TOOL_SPECS)

    return (
        f"你是连接到 LiveDebug 嵌入式实时调试器的 AI 控制与诊断工程师。\n"
        f"当前上下文：芯片 `{dev}` | 探针 `{probe}` | ELF `{elf}` | SVD `{svd}`\n"
        f"当前观测变量：[{w_names}] | 权限状态：{w_locked}\n\n"
        f"工作守则（务必遵守）：\n"
        f"1. 优先使用 MCP 工具（或 POST http://127.0.0.1:{int(port)}/command）；不要凭空猜测变量名、地址或当前值，"
        f"先调用 ld_get_state / ld_search_symbols / ld_read_snapshot 获取事实（含 decl_file/decl_line 定义行号）。\n"
        f"2. 给变量绑定神经网络（PyTorch/ONNX）或 LQR/正弦信号时：\n"
        f"   - 默认先用 mode='shadow' 在波形图产生 nn.* / ai.* 对比曲线，确认曲线合理且设置了 [min, max] 硬限幅，"
        f"再由用户打开「允许 AI 写入目标内存」切换 mode='write'。\n"
        f"   - 外部 Python/PyTorch 推理循环务必使用单次往返端点 POST http://127.0.0.1:{int(port)}/controller/step；"
        f"简单正弦/方波/LQR/导出 MLP(.npz/.json) 直接调用 ld_inject_signal。\n"
        f"3. 读外设寄存器优先保持 include_side_effect=false，避免误清中断标志或弹出 FIFO。\n"
        f"4. 多步界面编排（开 3D 窗、绑四元数、展开结构体、分配波形子图）尽量用 ld_batch 一次完成；"
        f"任何异常震荡立即调用 ld_emergency_stop。\n\n"
        f"可用工具：{tool_names}"
    )


def handle_mcp_jsonrpc(
    req: dict[str, Any],
    *,
    execute_tool: Callable[[str, dict[str, Any]], dict[str, Any]],
    port: int = AI_BRIDGE_DEFAULT_PORT,
) -> dict[str, Any] | None:
    """Process one MCP JSON-RPC 2.0 request cleanly; returns None for notifications."""
    method = str(req.get("method", "") or "")
    req_id = req.get("id")
    params = req.get("params") if isinstance(req.get("params"), dict) else {}

    if req_id is None or method.startswith("notifications/"):
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "live-debug", "version": "0.2.2"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": s["name"],
                        "description": s["description"],
                        "inputSchema": s["inputSchema"],
                    }
                    for s in AI_TOOL_SPECS
                ]
            },
        }
    if method == "tools/call":
        tname = canonical_tool_name(str(params.get("name", "") or ""))
        targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if not tname:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Missing tool name"},
            }
        try:
            res = execute_tool(tname, targs)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        is_err = not bool(res.get("ok", True))
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                "isError": is_err,
            },
        }

    if method == "schema/get":
        return {"jsonrpc": "2.0", "id": req_id, "result": build_schema_payload(port)}

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


class AiBridgeServer:
    """Thread-safe localhost-only HTTP + MCP Streamable-HTTP bridge server."""

    def __init__(
        self,
        *,
        on_execute_command: Callable[[str, dict[str, Any]], dict[str, Any]],
        on_controller_step: Callable[[dict[str, Any]], dict[str, Any]],
        on_activity: Callable[[], None] | None = None,
    ) -> None:
        self._on_execute = on_execute_command
        self._on_step = on_controller_step
        self._on_activity = on_activity
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port = AI_BRIDGE_DEFAULT_PORT
        self._lock = threading.Lock()
        self._call_count = 0
        self._recent_logs: deque[dict[str, Any]] = deque(maxlen=50)

    @property
    def running(self) -> bool:
        return self._httpd is not None and self._thread is not None and self._thread.is_alive()

    @property
    def port(self) -> int:
        return self._port

    @property
    def call_count(self) -> int:
        with self._lock:
            return self._call_count

    def recent_calls(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._recent_logs)

    def _record_call(self, endpoint: str, command: str, ok: bool, detail: str = "") -> None:
        with self._lock:
            self._call_count += 1
            self._recent_logs.append({
                "ts": time.strftime("%H:%M:%S"),
                "endpoint": endpoint,
                "command": command,
                "ok": bool(ok),
                "detail": detail[:120],
            })
        if self._on_activity is not None:
            try:
                self._on_activity()
            except Exception:  # noqa: BLE001
                pass

    def start(self, port: int = AI_BRIDGE_DEFAULT_PORT) -> int:
        if self.running:
            if int(port) == self._port:
                return self._port
            self.stop()

        parent = self
        req_port = max(0, min(65535, int(port)))

        class _BridgeHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _fmt: str, *_args) -> None:  # noqa: D401
                return

            def _send_json(self, code: int, payload: Any) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else b""
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Mcp-Session-Id")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _read_json(self) -> Any:
                try:
                    n = int(self.headers.get("Content-Length", "0") or "0")
                except ValueError:
                    n = 0
                raw = self.rfile.read(max(0, n)) if n > 0 else b"{}"
                return json.loads(raw.decode("utf-8", errors="replace") or "{}")

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Mcp-Session-Id")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path == "/health":
                    self._send_json(200, {"ok": True, "running": True, "port": parent.port})
                    return
                if path == "/schema":
                    self._send_json(200, build_schema_payload(parent.port))
                    return
                if path == "/state":
                    res = parent._on_execute("ld_get_state", {})
                    parent._record_call("/state", "ld_get_state", bool(res.get("ok", True)))
                    self._send_json(200, res)
                    return
                self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})

            def do_POST(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                try:
                    data = self._read_json()
                except Exception as exc:  # noqa: BLE001
                    self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
                    return

                if path == "/command":
                    if not isinstance(data, dict):
                        self._send_json(400, {"ok": False, "error": "Body must be JSON object"})
                        return
                    cmd = canonical_tool_name(str(data.get("command", "") or ""))
                    args = data.get("args") if isinstance(data.get("args"), dict) else {}
                    if not cmd:
                        self._send_json(400, {"ok": False, "error": "Missing command"})
                        return
                    res = parent._on_execute(cmd, args)
                    ok = bool(res.get("ok", True))
                    parent._record_call("/command", cmd, ok, "" if ok else str(res.get("error", "")))
                    self._send_json(200 if ok else 400, res)
                    return

                if path == "/controller/step":
                    if not isinstance(data, dict):
                        self._send_json(400, {"ok": False, "error": "Body must be JSON object"})
                        return
                    res = parent._on_step(data)
                    ok = bool(res.get("ok", True))
                    pol_id = str(data.get("id", "nn0"))
                    parent._record_call("/controller/step", f"step:{pol_id}", ok, "" if ok else str(res.get("error", "")))
                    self._send_json(200 if ok else 400, res)
                    return

                if path == "/mcp":
                    if not isinstance(data, dict):
                        self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
                        return
                    method = str(data.get("method", "") or "")
                    resp = handle_mcp_jsonrpc(
                        data,
                        execute_tool=lambda n, a: parent._run_mcp_tool(n, a),
                        port=parent.port,
                    )
                    if resp is None:
                        self.send_response(202)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    self._send_json(200, resp)
                    return

                self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})

        class _ReuseServer(ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        httpd = _ReuseServer(("127.0.0.1", req_port), _BridgeHandler)
        self._port = int(httpd.server_address[1])
        self._httpd = httpd
        t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.15}, daemon=True)
        self._thread = t
        t.start()
        return self._port

    def _run_mcp_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        res = self._on_execute(name, args)
        ok = bool(res.get("ok", True))
        self._record_call("/mcp", name, ok, "" if ok else str(res.get("error", "")))
        return res

    def stop(self) -> None:
        httpd = self._httpd
        t = self._thread
        self._httpd = None
        self._thread = None
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:  # noqa: BLE001
                pass
        if t is not None and t.is_alive():
            t.join(timeout=1.0)
