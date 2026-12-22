"""Embedded Lua 5.1 runtime for DaCai HMI virtual screen simulation.

Uses the system ``liblua5.1.so.0`` via ``ctypes`` (zero extra Python dependencies)
so compiled ``main.lua`` scripts run under the exact Lua 5.1.5 VM semantics used
by DaCai M-series serial screens (including ``uart_free_protocol = 1``, 0-based
RX byte tables, raw GBK byte strings, timers, and 1 Hz systick).
"""

from __future__ import annotations

import ctypes
import ctypes.util
from dataclasses import dataclass
import threading
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from visualtft_linux.simulator.engine import SimulatorEngine

# Lua 5.1.5 ABI constants (from lua.h)
LUA_GLOBALSINDEX = -10002

LUA_TNIL = 0
LUA_TBOOLEAN = 1
LUA_TLIGHTUSERDATA = 2
LUA_TNUMBER = 3
LUA_TSTRING = 4
LUA_TTABLE = 5
LUA_TFUNCTION = 6

LUA_C_FUNCTION = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)


def find_lua51_library() -> str | None:
    """Locate system liblua5.1 shared library, or return None if unavailable."""
    found = ctypes.util.find_library("lua5.1")
    if found:
        return found
    for candidate in ("liblua5.1.so.0", "liblua5.1.so"):
        try:
            ctypes.CDLL(candidate)
            return candidate
        except OSError:
            continue
    return None


@dataclass
class LuaTimerState:
    timer_id: int
    interval_ms: int
    countdown: int = 0
    repeat: int = 0  # 0 = infinite per DaCai M-series API
    fired_count: int = 0
    accum_ms: float = 0.0


class DacaiLuaRuntime:
    """ctypes-backed Lua 5.1 VM exposing DaCai M-series HMI APIs."""

    def __init__(
        self,
        engine: SimulatorEngine,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        lib_name = find_lua51_library()
        if not lib_name:
            raise RuntimeError("liblua5.1.so.0 not found; install liblua5.1-0 to run Lua scripts")

        self.engine = engine
        self._on_error = on_error
        self._lock = threading.RLock()
        self._c_callbacks: list[object] = []

        self.uart_free_protocol: bool = False
        self.uart_timeout: tuple[int, int] = (0, 0)
        self.timers: dict[int, LuaTimerState] = {}
        self.errors: list[str] = []
        self._systick_accum_ms: float = 0.0

        self.lib = ctypes.CDLL(lib_name)
        self._bind_c_api()

        self._L: int | None = self.lib.luaL_newstate()
        if not self._L:
            raise RuntimeError("luaL_newstate() failed")
        self.lib.luaL_openlibs(self._L)
        self._register_dacai_apis()

    def _bind_c_api(self) -> None:
        lib = self.lib
        lib.luaL_newstate.argtypes = []
        lib.luaL_newstate.restype = ctypes.c_void_p

        lib.luaL_openlibs.argtypes = [ctypes.c_void_p]
        lib.luaL_openlibs.restype = None

        lib.lua_close.argtypes = [ctypes.c_void_p]
        lib.lua_close.restype = None

        lib.luaL_loadbuffer.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p]
        lib.luaL_loadbuffer.restype = ctypes.c_int

        lib.lua_pcall.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.lua_pcall.restype = ctypes.c_int

        lib.lua_pushcclosure.argtypes = [ctypes.c_void_p, LUA_C_FUNCTION, ctypes.c_int]
        lib.lua_pushcclosure.restype = None

        lib.lua_setfield.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p]
        lib.lua_setfield.restype = None

        lib.lua_getfield.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p]
        lib.lua_getfield.restype = None

        lib.lua_pushinteger.argtypes = [ctypes.c_void_p, ctypes.c_ssize_t]
        lib.lua_pushinteger.restype = None

        lib.lua_pushnumber.argtypes = [ctypes.c_void_p, ctypes.c_double]
        lib.lua_pushnumber.restype = None

        lib.lua_pushlstring.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
        lib.lua_pushlstring.restype = None

        lib.lua_pushnil.argtypes = [ctypes.c_void_p]
        lib.lua_pushnil.restype = None

        lib.lua_createtable.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        lib.lua_createtable.restype = None

        lib.lua_rawseti.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        lib.lua_rawseti.restype = None

        lib.lua_rawgeti.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        lib.lua_rawgeti.restype = None

        lib.lua_tointeger.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.lua_tointeger.restype = ctypes.c_ssize_t

        lib.lua_tonumber.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.lua_tonumber.restype = ctypes.c_double

        lib.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_size_t)]
        lib.lua_tolstring.restype = ctypes.c_void_p

        lib.lua_type.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.lua_type.restype = ctypes.c_int

        lib.lua_gettop.argtypes = [ctypes.c_void_p]
        lib.lua_gettop.restype = ctypes.c_int

        lib.lua_settop.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.lua_settop.restype = None

    def _report_error(self, context: str, msg: str) -> None:
        full = f"{context}: {msg}"
        self.errors.append(full)
        if self._on_error:
            self._on_error(full)

    def _read_lstring(self, L: int, idx: int) -> bytes:
        ln = ctypes.c_size_t(0)
        ptr = self.lib.lua_tolstring(L, idx, ctypes.byref(ln))
        if not ptr:
            return b""
        return ctypes.string_at(ptr, ln.value)

    def _pop_error_str(self, L: int) -> str:
        raw = self._read_lstring(L, -1)
        self.lib.lua_settop(L, -2)
        return raw.decode("utf-8", errors="replace")

    def _register_fn(self, name: str, py_fn: Callable[[int], int]) -> None:
        c_fn = LUA_C_FUNCTION(py_fn)
        self._c_callbacks.append(c_fn)
        self.lib.lua_pushcclosure(self._L, c_fn, 0)
        self.lib.lua_setfield(self._L, LUA_GLOBALSINDEX, name.encode("ascii"))

    def _register_dacai_apis(self) -> None:
        lib = self.lib
        eng = self.engine

        def api_set_text(L: int) -> int:
            nargs = lib.lua_gettop(L)
            if nargs >= 3:
                scr = int(lib.lua_tointeger(L, 1))
                ctrl = int(lib.lua_tointeger(L, 2))
                raw = self._read_lstring(L, 3)
                eng.lua_set_text(scr, ctrl, raw)
            return 0

        def api_get_text(L: int) -> int:
            if lib.lua_gettop(L) >= 2:
                scr = int(lib.lua_tointeger(L, 1))
                ctrl = int(lib.lua_tointeger(L, 2))
                raw = eng.lua_get_text(scr, ctrl)
                lib.lua_pushlstring(L, raw, len(raw))
                return 1
            lib.lua_pushlstring(L, b"", 0)
            return 1

        def api_set_value(L: int) -> int:
            if lib.lua_gettop(L) >= 3:
                scr = int(lib.lua_tointeger(L, 1))
                ctrl = int(lib.lua_tointeger(L, 2))
                t = lib.lua_type(L, 3)
                if t == LUA_TNUMBER:
                    val: int | float | bytes = float(lib.lua_tonumber(L, 3))
                    if val.is_integer():
                        val = int(val)
                elif t == LUA_TSTRING:
                    val = self._read_lstring(L, 3)
                else:
                    val = int(lib.lua_tointeger(L, 3))
                eng.lua_set_value(scr, ctrl, val)
            return 0

        def api_get_value(L: int) -> int:
            if lib.lua_gettop(L) >= 2:
                scr = int(lib.lua_tointeger(L, 1))
                ctrl = int(lib.lua_tointeger(L, 2))
                val = eng.lua_get_value(scr, ctrl)
                if isinstance(val, float) and not val.is_integer():
                    lib.lua_pushnumber(L, val)
                else:
                    lib.lua_pushinteger(L, int(val))
                return 1
            lib.lua_pushinteger(L, 0)
            return 1

        def api_set_visible(L: int) -> int:
            if lib.lua_gettop(L) >= 3:
                scr = int(lib.lua_tointeger(L, 1))
                ctrl = int(lib.lua_tointeger(L, 2))
                vis = int(lib.lua_tointeger(L, 3)) != 0
                eng.lua_set_visible(scr, ctrl, vis)
            return 0

        def api_set_enable(L: int) -> int:
            if lib.lua_gettop(L) >= 3:
                scr = int(lib.lua_tointeger(L, 1))
                ctrl = int(lib.lua_tointeger(L, 2))
                en = int(lib.lua_tointeger(L, 3)) != 0
                eng.lua_set_enable(scr, ctrl, en)
            return 0

        def api_change_screen(L: int) -> int:
            if lib.lua_gettop(L) >= 1:
                scr = int(lib.lua_tointeger(L, 1))
                # Do NOT re-enter on_screen_change synchronously; matches DaCai firmware.
                eng.switch_page(scr, notify_host=False, trigger_lua=False)
            return 0

        def api_set_date_time(L: int) -> int:
            if lib.lua_gettop(L) >= 6:
                y = int(lib.lua_tointeger(L, 1))
                mo = int(lib.lua_tointeger(L, 2))
                d = int(lib.lua_tointeger(L, 3))
                h = int(lib.lua_tointeger(L, 4))
                mn = int(lib.lua_tointeger(L, 5))
                s = int(lib.lua_tointeger(L, 6))
                eng.set_rtc_datetime(y, mo, d, h, mn, s)
            return 0

        def api_get_date_time(L: int) -> int:
            dt = eng.now_rtc()
            wd = dt.isoweekday() % 7  # 0=Sun..6=Sat
            lib.lua_pushinteger(L, dt.year)
            lib.lua_pushinteger(L, dt.month)
            lib.lua_pushinteger(L, dt.day)
            lib.lua_pushinteger(L, dt.hour)
            lib.lua_pushinteger(L, dt.minute)
            lib.lua_pushinteger(L, dt.second)
            lib.lua_pushinteger(L, wd)
            return 7

        def api_start_timer(L: int) -> int:
            nargs = lib.lua_gettop(L)
            if nargs >= 2:
                tid = int(lib.lua_tointeger(L, 1))
                ms = max(10, int(lib.lua_tointeger(L, 2)))
                cd = int(lib.lua_tointeger(L, 3)) if nargs >= 3 else 0
                rep = max(0, int(lib.lua_tointeger(L, 4))) if nargs >= 4 else 0
                self.timers[tid] = LuaTimerState(
                    timer_id=tid,
                    interval_ms=ms,
                    countdown=cd,
                    repeat=rep,
                )
            return 0

        def api_stop_timer(L: int) -> int:
            if lib.lua_gettop(L) >= 1:
                tid = int(lib.lua_tointeger(L, 1))
                self.timers.pop(tid, None)
            return 0

        def api_set_text_roll(L: int) -> int:
            if lib.lua_gettop(L) >= 3:
                scr = int(lib.lua_tointeger(L, 1))
                ctrl = int(lib.lua_tointeger(L, 2))
                sp = max(0, int(lib.lua_tointeger(L, 3)))
                eng.lua_set_text_roll(scr, ctrl, sp)
            return 0

        def api_uart_set_timeout(L: int) -> int:
            nargs = lib.lua_gettop(L)
            t1 = int(lib.lua_tointeger(L, 1)) if nargs >= 1 else 0
            t2 = int(lib.lua_tointeger(L, 2)) if nargs >= 2 else 0
            self.uart_timeout = (t1, t2)
            return 0

        def api_uart_send_data(L: int) -> int:
            if lib.lua_gettop(L) >= 1 and lib.lua_type(L, 1) == LUA_TTABLE:
                lib.lua_rawgeti(L, 1, 0)
                has_zero = lib.lua_type(L, -1) != LUA_TNIL
                lib.lua_settop(L, -2)
                idx = 0 if has_zero else 1
                buf = bytearray()
                while idx <= 65535:
                    lib.lua_rawgeti(L, 1, idx)
                    t = lib.lua_type(L, -1)
                    if t == LUA_TNUMBER:
                        buf.append(int(lib.lua_tointeger(L, -1)) & 0xFF)
                        lib.lua_settop(L, -2)
                        idx += 1
                    else:
                        lib.lua_settop(L, -2)
                        break
                if buf:
                    eng.lua_uart_send(bytes(buf))
            return 0

        def api_redraw(L: int) -> int:
            eng.lua_redraw()
            return 0

        self._register_fn("set_text", api_set_text)
        self._register_fn("get_text", api_get_text)
        self._register_fn("set_value", api_set_value)
        self._register_fn("get_value", api_get_value)
        self._register_fn("set_visiable", api_set_visible)
        self._register_fn("set_visible", api_set_visible)
        self._register_fn("set_enable", api_set_enable)
        self._register_fn("change_screen", api_change_screen)
        self._register_fn("set_date_time", api_set_date_time)
        self._register_fn("get_date_time", api_get_date_time)
        self._register_fn("start_timer", api_start_timer)
        self._register_fn("stop_timer", api_stop_timer)
        self._register_fn("set_text_roll", api_set_text_roll)
        self._register_fn("uart_set_timeout", api_uart_set_timeout)
        self._register_fn("uart_send_data", api_uart_send_data)
        self._register_fn("redraw", api_redraw)

    def load_script(self, lua_source: bytes | str, chunk_name: str = "@main.lua") -> bool:
        """Load and execute main.lua chunk. Returns True on success."""
        with self._lock:
            if not self._L:
                return False
            if isinstance(lua_source, bytes):
                raw = lua_source
            else:
                try:
                    raw = lua_source.encode("latin1")
                except UnicodeEncodeError:
                    raw = lua_source.encode("utf-8", errors="replace")

            top = self.lib.lua_gettop(self._L)
            try:
                rc = self.lib.luaL_loadbuffer(self._L, raw, len(raw), chunk_name.encode("utf-8"))
                if rc != 0:
                    err = self._pop_error_str(self._L)
                    self._report_error("Lua compile error", err)
                    return False
                rc = self.lib.lua_pcall(self._L, 0, 0, 0)
                if rc != 0:
                    err = self._pop_error_str(self._L)
                    self._report_error("Lua load error", err)
                    return False

                self.lib.lua_getfield(self._L, LUA_GLOBALSINDEX, b"uart_free_protocol")
                if self.lib.lua_type(self._L, -1) == LUA_TNUMBER:
                    self.uart_free_protocol = int(self.lib.lua_tointeger(self._L, -1)) == 1
                else:
                    self.uart_free_protocol = False
                return True
            finally:
                self.lib.lua_settop(self._L, top)

    def _call_global(self, fn_name: str, push_args: Callable[[int], int] | None = None) -> bool:
        with self._lock:
            if not self._L:
                return False
            L = self._L
            top = self.lib.lua_gettop(L)
            try:
                self.lib.lua_getfield(L, LUA_GLOBALSINDEX, fn_name.encode("ascii"))
                if self.lib.lua_type(L, -1) != LUA_TFUNCTION:
                    return False
                nargs = push_args(L) if push_args else 0
                rc = self.lib.lua_pcall(L, nargs, 0, 0)
                if rc != 0:
                    err = self._pop_error_str(L)
                    self._report_error(fn_name, err)
                    return False
                return True
            finally:
                self.lib.lua_settop(L, top)

    def call_on_init(self) -> bool:
        return self._call_global("on_init")

    def call_on_uart_recv_data(self, data: bytes) -> bool:
        if not data:
            return False

        def push(L: int) -> int:
            # Match DaCai DC10600KM070 firmware: 0-based byte table {[0]=b0, [1]=b1, ...}
            self.lib.lua_createtable(L, len(data), 1)
            for idx, b in enumerate(data):
                self.lib.lua_pushinteger(L, b)
                self.lib.lua_rawseti(L, -2, idx)
            return 1

        return self._call_global("on_uart_recv_data", push)

    def call_on_screen_change(self, screen_id: int) -> bool:
        def push(L: int) -> int:
            self.lib.lua_pushinteger(L, int(screen_id))
            return 1

        return self._call_global("on_screen_change", push)

    def call_on_control_notify(self, screen_id: int, control_id: int, value: int) -> bool:
        def push(L: int) -> int:
            self.lib.lua_pushinteger(L, int(screen_id))
            self.lib.lua_pushinteger(L, int(control_id))
            self.lib.lua_pushinteger(L, int(value))
            return 3

        return self._call_global("on_control_notify", push)

    def call_on_timer(self, timer_id: int) -> bool:
        def push(L: int) -> int:
            self.lib.lua_pushinteger(L, int(timer_id))
            return 1

        return self._call_global("on_timer", push)

    def call_on_systick(self) -> bool:
        return self._call_global("on_systick")

    def tick(self, elapsed_ms: int) -> bool:
        """Advance 1 Hz systick and active Lua timers. Returns True if any fired."""
        if elapsed_ms <= 0 or not self._L:
            return False
        fired = False
        with self._lock:
            self._systick_accum_ms += elapsed_ms
            while self._systick_accum_ms >= 1000.0:
                self._systick_accum_ms -= 1000.0
                self.call_on_systick()
                fired = True

            # Snapshot so callbacks may safely call start_timer / stop_timer
            for tid, st in list(self.timers.items()):
                if self.timers.get(tid) is not st:
                    continue
                st.accum_ms += elapsed_ms
                interval = max(10, st.interval_ms)
                while st.accum_ms >= interval:
                    if self.timers.get(tid) is not st:
                        break
                    st.accum_ms -= interval
                    st.fired_count += 1
                    self.call_on_timer(tid)
                    fired = True
                    if st.repeat > 0 and st.fired_count >= st.repeat:
                        if self.timers.get(tid) is st:
                            self.timers.pop(tid, None)
                        break
        return fired

    def close(self) -> None:
        with self._lock:
            self.timers.clear()
            if self._L:
                self.lib.lua_close(self._L)
                self._L = None
