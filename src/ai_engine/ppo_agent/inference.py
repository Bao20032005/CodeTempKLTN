"""
inference.py — Giai Đoạn 6: Live Inference với PPO Agent (CSV-trained)
=======================================================================
Triển khai PPO Agent vào môi trường thực tế ở chế độ INFERENCE / DEPLOYMENT.

Luồng hoạt động (mỗi 10 giây):
  1. Thu thập telemetry từ Gauge Exporter (:9303) / Faucet (:9302)
  2. Áp dụng baseline NONE guard nếu Exporter không trả về RAM/CPU
  3. Chuẩn hóa state vector qua MinMaxScaler (fit từ CSV gốc)
  4. PPO.predict(obs, deterministic=True) → action a_t ∈ {0,1,2,3}
  5. Thực thi hành động qua ActionExecutor (Faucet REST API hoặc dry-run)
  6. Ghi log quyết định ra file và stdout

Model chuẩn: data/models/ppo_sdn_base_model.zip (đạt 7/7 PASS Bảng 8)

Ánh xạ action:
  a=0  NO_OP           → Giữ nguyên (NONE / SOFT_WARNING / TEMP_WARNING)
  a=1  RESET_PORTS     → Bật lại cổng bị Down (PORT_FAULT / LINK_FAULT)
  a=2  RESTART_SWITCH  → Reload Faucet config DP (FAUCET_RELOAD / LINK_FAULT)
  a=3  BESPOKE_HEAL    → Flush + repush flow rules (FLOW_ERROR)

Baseline NONE (khi Exporter trả về 0 cho RAM/CPU):
  ccpu=8.23, cres_mem=66_040_995, cvirt_mem=79_052_804,
  fsent=1102.97, ferr=0, fconn=21, fdisc=0, pdown=0

Cách sử dụng:
  # Bước 1: Lưu scaler từ CSV (chỉ chạy 1 lần):
  python -m ai_engine.ppo_agent.inference --save-scaler

  # Bước 2: Dry-run inference (không tác động thực sự):
  python -m ai_engine.ppo_agent.inference --dry-run

  # Bước 3: Live inference (gọi Faucet API thực sự):
  python -m ai_engine.ppo_agent.inference --no-dry-run --faucet-url http://localhost:9302
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np

# Fix Windows console UTF-8 encoding
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Hằng số
# ---------------------------------------------------------------------------

STATE_COLUMNS = ["ccpu", "cres_mem", "cvirt_mem", "fsent", "ferr", "fconn", "fdisc", "pdown"]

ACTION_NAMES = {
    0: "NO_OP",
    1: "RESET_PORTS",
    2: "RESTART_SWITCH",
    3: "BESPOKE_SELF_HEAL",
}

# Baseline khi Exporter không trả về RAM/CPU (giá trị điển hình từ dataset)
# Dùng thay thế khi cres_mem == 0 và cvirt_mem == 0 cùng lúc
BASELINE_NONE: Dict[str, float] = {
    "ccpu":      8.23,
    "cres_mem":  66_040_995.0,
    "cvirt_mem": 79_052_804.0,
    "fsent":     1_102.97,
    "ferr":      0.0,
    "fconn":     21.0,
    "fdisc":     0.0,
    "pdown":     0.0,
}

DEFAULT_MODEL_PATH  = "data/models/ppo_sdn_base_model"
DEFAULT_SCALER_PATH = "data/models/scaler.joblib"
DEFAULT_CSV_PATH    = "data/sdn_telemetry_dataset.csv"
DEFAULT_LOG_PATH    = "data/logs/inference_decisions.jsonl"
DEFAULT_INTERVAL    = 10.0


# ---------------------------------------------------------------------------
# SDNInference — Live Inference Engine
# ---------------------------------------------------------------------------

class SDNInference:
    """
    Live Inference Engine cho PPO Self-Healing Agent.

    Tải model đã train từ CSV (ppo_sdn_base_model.zip),
    thu thập telemetry thực tế mỗi 10 giây,
    ra quyết định deterministic và thực thi hành động.

    Parameters
    ----------
    model_path : str | Path
        Đường dẫn PPO model .zip (không cần đuôi .zip).
        Mặc định: data/models/ppo_sdn_base_model
    scaler_path : str | Path
        Đường dẫn MinMaxScaler .joblib đã fit từ CSV gốc.
        Mặc định: data/models/scaler.joblib
    csv_path : str | Path
        Đường dẫn dataset CSV gốc (dùng để fit scaler nếu chưa có .joblib).
        Mặc định: data/sdn_telemetry_dataset.csv
    dry_run : bool
        True = không gọi Faucet thực sự (chỉ log). Mặc định: True (an toàn).
    interval_sec : float
        Chu kỳ inference (giây). Mặc định: 10.0s.
    faucet_api_url : str | None
        Base URL Faucet REST API (vd: "http://localhost:9302").
    log_path : str | Path
        File log quyết định JSONL. Mặc định: data/logs/inference_decisions.jsonl
    config_path : str
        Đường dẫn config telemetry YAML cho TelemetryCollector.
    """

    def __init__(
        self,
        model_path: str | Path = DEFAULT_MODEL_PATH,
        scaler_path: str | Path = DEFAULT_SCALER_PATH,
        csv_path: str | Path = DEFAULT_CSV_PATH,
        dry_run: bool = True,
        interval_sec: float = DEFAULT_INTERVAL,
        faucet_api_url: Optional[str] = None,
        log_path: str | Path = DEFAULT_LOG_PATH,
        config_path: str = "config/telemetry_config.yaml",
    ) -> None:
        self.model_path     = Path(model_path)
        self.scaler_path    = Path(scaler_path)
        self.csv_path       = Path(csv_path)
        self.dry_run        = dry_run
        self.interval_sec   = interval_sec
        self.faucet_api_url = faucet_api_url or "http://localhost:9302"
        self.log_path       = Path(log_path)
        self.config_path    = config_path

        self._model     = None
        self._scaler    = None
        self._collector = None
        self._executor  = None
        self._running   = False

    # -----------------------------------------------------------------------
    # Setup
    # -----------------------------------------------------------------------

    def load_model(self) -> None:
        """Tải PPO model (weights only, có fallback tương thích đa phiên bản Python/NumPy/SB3)."""
        model_zip = Path(str(self.model_path) + ".zip")
        if not model_zip.exists():
            raise FileNotFoundError(
                f"[SDNInference] Model không tồn tại: {model_zip}\n"
                "  → Chạy train trước: python -m ai_engine.ppo_agent.train"
            )

        try:
            from stable_baselines3 import PPO
        except ImportError:
            raise ImportError(
                "[SDNInference] Cần cài stable-baselines3:\n"
                "  pip install stable-baselines3[extra]"
            )

        try:
            # Load chuẩn SB3 (khi cùng thế hệ Python/NumPy/SB3)
            self._model = PPO.load(str(self.model_path), device="cpu")
            logger.info("[SDNInference] ✅ Model đã tải: %s.zip", self.model_path)
            return
        except Exception as exc:
            logger.warning(
                "[SDNInference] PPO.load() trực tiếp lỗi (%s: %s) — chuyển sang nạp weights tương thích từ policy.pth",
                type(exc).__name__,
                exc,
            )

        self._model = self._load_model_compat_from_zip(model_zip, PPO)
        logger.info("[SDNInference] ✅ Model đã tải qua chế độ tương thích: %s", model_zip)

    @staticmethod
    def _load_model_compat_from_zip(model_zip: Path, ppo_cls: Any) -> Any:
        """Nạp trực tiếp trọng số policy.pth trong .zip để tránh lệch cloudpickle/NumPy giữa các bản Python."""
        import io
        import zipfile
        import gymnasium as gym
        import torch

        with zipfile.ZipFile(model_zip, "r") as zf:
            if "policy.pth" not in zf.namelist():
                raise RuntimeError(f"Không tìm thấy policy.pth trong {model_zip}")
            raw_pth = zf.read("policy.pth")

        try:
            state_dict = torch.load(io.BytesIO(raw_pth), map_location="cpu", weights_only=True)
        except TypeError:
            # PyTorch cũ (<1.13) không có tham số weights_only
            state_dict = torch.load(io.BytesIO(raw_pth), map_location="cpu")

        in_dim = int(state_dict["mlp_extractor.policy_net.0.weight"].shape[1])
        n_actions = int(state_dict["action_net.weight"].shape[0])
        net_arch: list[int] = []
        idx = 0
        while f"mlp_extractor.policy_net.{idx}.weight" in state_dict:
            net_arch.append(int(state_dict[f"mlp_extractor.policy_net.{idx}.weight"].shape[0]))
            idx += 2

        class _CompatEnv(gym.Env):
            def __init__(self):
                self.observation_space = gym.spaces.Box(
                    low=0.0, high=1.0, shape=(in_dim,), dtype=np.float32
                )
                self.action_space = gym.spaces.Discrete(n_actions)

            def reset(self, seed=None, options=None):
                return np.zeros(in_dim, dtype=np.float32), {}

            def step(self, action):
                return np.zeros(in_dim, dtype=np.float32), 0.0, True, False, {}

        compat_model = ppo_cls(
            "MlpPolicy",
            _CompatEnv(),
            policy_kwargs={"net_arch": net_arch or [64, 64]},
            device="cpu",
            verbose=0,
        )
        compat_model.policy.load_state_dict(state_dict)
        compat_model.policy.eval()
        return compat_model

    def load_scaler(self) -> None:
        """
        Tải MinMaxScaler từ .joblib.
        Nếu lệch phiên bản sklearn/numpy -> dùng scaler_params.json hoặc tự fit từ CSV gốc.
        """
        try:
            import joblib
        except ImportError:
            raise ImportError("Cần cài joblib: pip install joblib")

        if self.scaler_path.exists():
            try:
                self._scaler = joblib.load(str(self.scaler_path))
                logger.info("[SDNInference] ✅ Scaler tải từ: %s", self.scaler_path)
                return
            except Exception as exc:
                logger.warning(
                    "[SDNInference] Lỗi tải %s (%s) — thử nạp fallback JSON/CSV...",
                    self.scaler_path,
                    exc,
                )

        params_json = self.scaler_path.with_name("scaler_params.json")
        if params_json.exists():
            try:
                from sklearn.preprocessing import MinMaxScaler
                params = json.loads(params_json.read_text(encoding="utf-8"))
                scaler = MinMaxScaler(feature_range=tuple(params.get("feature_range", [0.0, 1.0])))
                scaler.data_min_ = np.asarray(params["data_min"], dtype=np.float64)
                scaler.data_max_ = np.asarray(params["data_max"], dtype=np.float64)
                scaler.data_range_ = scaler.data_max_ - scaler.data_min_
                scaler.scale_ = np.asarray(params["scale"], dtype=np.float64)
                scaler.min_ = np.asarray(params["min"], dtype=np.float64)
                scaler.n_features_in_ = int(params.get("n_features_in", len(scaler.data_min_)))
                scaler.n_samples_seen_ = 1
                self._scaler = scaler
                logger.info("[SDNInference] ✅ Scaler khôi phục từ: %s", params_json)
                return
            except Exception as exc:
                logger.warning("[SDNInference] Không nạp được %s (%s)", params_json, exc)

        logger.warning("[SDNInference] Tự fit scaler từ CSV (%s)...", self.csv_path)
        self._fit_and_save_scaler()

    def _fit_and_save_scaler(self) -> None:
        """Fit MinMaxScaler trên CSV gốc và lưu .joblib."""
        try:
            import joblib
            import pandas as pd
            from sklearn.preprocessing import MinMaxScaler
        except ImportError:
            raise ImportError("Cần cài: pip install pandas scikit-learn joblib")

        if not self.csv_path.exists():
            raise FileNotFoundError(
                f"[SDNInference] Dataset CSV không tồn tại: {self.csv_path}"
            )

        df = pd.read_csv(self.csv_path, on_bad_lines="skip")

        # Chuẩn hóa tên cột
        rename_map = {
            "c_cpu": "ccpu", "c_res_mem": "cres_mem", "c_virt_mem": "cvirt_mem",
            "f_sent": "fsent", "f_err": "ferr", "f_conn": "fconn",
            "f_disc": "fdisc", "p_down": "pdown",
        }
        df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

        # Lọc chỉ dữ liệu OK
        if "data_quality" in df.columns:
            df = df[df["data_quality"] == "OK"]

        missing = [c for c in STATE_COLUMNS if c not in df.columns]
        if missing:
            raise ValueError(f"[SDNInference] Dataset thiếu cột: {missing}")

        raw = df[STATE_COLUMNS].values.astype(np.float32)
        scaler = __import__(
            "sklearn.preprocessing", fromlist=["MinMaxScaler"]
        ).MinMaxScaler(feature_range=(0.0, 1.0))
        scaler.fit(raw)

        self.scaler_path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(scaler, str(self.scaler_path))
        self._scaler = scaler

        logger.info(
            "[SDNInference] ✅ Scaler fit trên %d mẫu → lưu: %s",
            len(raw), self.scaler_path,
        )
        print(f"  ✅ Scaler đã lưu → {self.scaler_path} (fit trên {len(raw)} mẫu)")

    def setup_collector(self) -> None:
        """Khởi tạo TelemetryCollector để thu thập telemetry thực tế."""
        try:
            from ai_engine.telemetry.collector import TelemetryCollector
        except ImportError as e:
            raise ImportError(f"[SDNInference] Không import được TelemetryCollector: {e}")

        self._collector = TelemetryCollector(config_path_or_dict=self.config_path)
        logger.info("[SDNInference] ✅ TelemetryCollector sẵn sàng (interval=10s)")

    def setup_executor(self) -> None:
        """Khởi tạo ActionExecutor để thực thi hành động."""
        try:
            from ai_engine.ppo_agent.action_executor import ActionExecutor
        except ImportError as e:
            raise ImportError(f"[SDNInference] Không import được ActionExecutor: {e}")

        self._executor = ActionExecutor(
            faucet_api_url=self.faucet_api_url,
            dry_run=self.dry_run,
        )
        mode = "DRY-RUN" if self.dry_run else "LIVE"
        logger.info("[SDNInference] ✅ ActionExecutor sẵn sàng [%s]", mode)

    def setup_log(self) -> None:
        """Tạo thư mục và file log quyết định."""
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        logger.info("[SDNInference] ✅ Log quyết định → %s", self.log_path)

    # -----------------------------------------------------------------------
    # Telemetry & Preprocessing
    # -----------------------------------------------------------------------

    def collect_state(self) -> Tuple[np.ndarray, str, Dict[str, Any]]:
        """
        Thu thập telemetry từ Exporter và trả về:
          - raw_vec: np.ndarray (8,) — giá trị thô
          - fault_label: str — nhãn lỗi từ fault_log
          - context: dict — {target_dpid, target_port, error_cookie, ...}

        QUAN TRỌNG: Hàm này thu thập telemetry mà KHÔNG ghi vào CSV gốc.
        (Ghi CSV là việc của collector.run() trong pipeline thu thập dữ liệu,
         không phải của inference engine)
        """
        if self._collector is None:
            raise RuntimeError("[SDNInference] Gọi setup_collector() trước.")

        # Thu thập trực tiếp từ Exporter (không dùng Prometheus server)
        success, raw_metrics, ctx = self._collector.query_direct_exporters()

        if not success:
            logger.warning("[SDNInference] Exporter không phản hồi — dùng baseline NONE")
            raw_metrics = dict(BASELINE_NONE)

        # Baseline NONE guard: nếu RAM = 0 → Faucet chưa báo cáo → dùng baseline
        if raw_metrics.get("cres_mem", 0.0) == 0.0 and raw_metrics.get("cvirt_mem", 0.0) == 0.0:
            logger.warning(
                "[SDNInference] cres_mem=0 và cvirt_mem=0 → Áp dụng baseline NONE"
            )
            for k, v in BASELINE_NONE.items():
                if raw_metrics[k] == 0.0:
                    raw_metrics[k] = v

        # Lấy fault_label từ fault_log
        fault_label, duration_sec = self._collector.fault_reader.get_current_fault()

        # Tính delta cho counter monotonic (ccpu, fsent, ferr, fdisc)
        delta_keys = ("ccpu", "fsent", "ferr", "fdisc")
        computed: Dict[str, float] = {}
        for key in delta_keys:
            current_val = raw_metrics.get(key, 0.0)
            prev_val = self._collector._prev_counters.get(key)
            if prev_val is None:
                computed[key] = 0.0
            elif current_val < prev_val:
                computed[key] = current_val  # counter reset
            else:
                computed[key] = current_val - prev_val
            self._collector._prev_counters[key] = current_val

        computed["cres_mem"]  = raw_metrics.get("cres_mem", BASELINE_NONE["cres_mem"])
        computed["cvirt_mem"] = raw_metrics.get("cvirt_mem", BASELINE_NONE["cvirt_mem"])
        computed["fconn"]     = raw_metrics.get("fconn", 0.0)
        computed["pdown"]     = raw_metrics.get("pdown", 0.0)

        # Xây dựng raw_vec theo thứ tự STATE_COLUMNS
        raw_vec = np.array(
            [computed[c] for c in STATE_COLUMNS],
            dtype=np.float32
        )

        context = {
            "target_dpid":        ctx.target_dpid,
            "target_port":        ctx.target_port,
            "error_cookie":       ctx.error_cookie,
            "disconnected_dpids": list(getattr(ctx, "disconnected_dpids", []) or []),
            "fault_label":        fault_label,
            "duration_sec":       round(duration_sec, 2),
        }

        return raw_vec, fault_label, context

    def preprocess(self, raw_vec: np.ndarray) -> np.ndarray:
        """
        Chuẩn hóa raw state vector → [0, 1]^8 bằng MinMaxScaler đã fit từ CSV.
        Clip an toàn để tránh out-of-distribution.
        """
        if self._scaler is None:
            raise RuntimeError("[SDNInference] Scaler chưa tải. Gọi load_scaler() trước.")
        s_norm = self._scaler.transform(raw_vec.reshape(1, -1))[0]
        s_norm = np.clip(s_norm, 0.0, 1.0).astype(np.float32)
        return s_norm

    # -----------------------------------------------------------------------
    # Inference
    # -----------------------------------------------------------------------

    def predict(self, s_normalized: np.ndarray) -> int:
        """
        Inference deterministic: a_t = argmax π(·|s_t).
        Không cập nhật gradient — chỉ đọc policy network.
        """
        if self._model is None:
            raise RuntimeError("[SDNInference] Model chưa tải. Gọi load_model() trước.")
        action, _ = self._model.predict(s_normalized, deterministic=True)
        return int(action)

    # -----------------------------------------------------------------------
    # Logging
    # -----------------------------------------------------------------------

    def _log_decision(
        self,
        step: int,
        raw_vec: np.ndarray,
        s_norm: np.ndarray,
        fault_label: str,
        action: int,
        context: Dict[str, Any],
        exec_result_str: str,
    ) -> None:
        """Ghi quyết định ra JSONL log và stdout."""
        ts = datetime.now(timezone.utc).isoformat()
        action_name = ACTION_NAMES.get(action, f"UNKNOWN({action})")

        record = {
            "step":         step,
            "timestamp":    ts,
            "fault_label":  fault_label,
            "action":       action,
            "action_name":  action_name,
            "dry_run":      self.dry_run,
            "raw_state":    {c: float(v) for c, v in zip(STATE_COLUMNS, raw_vec)},
            "norm_state":   [round(float(v), 4) for v in s_norm],
            "context":      context,
            "exec_result":  exec_result_str,
        }

        # Ghi JSONL
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.warning("[SDNInference] Ghi log thất bại: %s", e)

        # In ra stdout
        mode_tag = "[DRY-RUN]" if self.dry_run else "[LIVE]"
        print(
            f"  Step {step:04d} | {ts[11:19]} {mode_tag}"
            f" | phi={fault_label:<14} | a={action}({action_name})"
            f" | {exec_result_str}",
            flush=True,
        )

    # -----------------------------------------------------------------------
    # Main inference loop
    # -----------------------------------------------------------------------

    def run_loop(self, max_steps: Optional[int] = None) -> None:
        """
        Vòng lặp inference liên tục mỗi 10 giây.

        Luồng mỗi chu kỳ:
          1. time.sleep(interval_sec)
          2. collect_state() → raw_vec, fault_label, context
          3. preprocess(raw_vec) → s_norm
          4. predict(s_norm) → action (deterministic=True)
          5. executor.execute(action, phi_t, context) → thực thi
          6. _log_decision(...) → log file + stdout

        Parameters
        ----------
        max_steps : int | None
            Số bước tối đa (None = chạy liên tục đến Ctrl+C).
        """
        # Kiểm tra đủ components
        if self._model is None:
            raise RuntimeError("Gọi load_model() trước khi run_loop()")
        if self._scaler is None:
            raise RuntimeError("Gọi load_scaler() trước khi run_loop()")
        if self._collector is None:
            raise RuntimeError("Gọi setup_collector() trước khi run_loop()")
        if self._executor is None:
            raise RuntimeError("Gọi setup_executor() trước khi run_loop()")

        mode = "DRY-RUN" if self.dry_run else "LIVE"
        print(f"\n{'='*70}")
        print(f"  GIAI ĐOẠN 6: SDN SELF-HEALING — LIVE INFERENCE [{mode}]")
        print(f"  Model   : {self.model_path}.zip")
        print(f"  Scaler  : {self.scaler_path}")
        print(f"  Interval: {self.interval_sec}s | Ctrl+C để dừng")
        print(f"  Log     : {self.log_path}")
        print(f"{'='*70}\n")

        logger.info(
            "[SDNInference] ═══ BẮT ĐẦU INFERENCE ═══ Mode=%s | Interval=%.1fs | Model=%s",
            mode, self.interval_sec, self.model_path,
        )

        self._running = True
        step = 0

        # Thu thập ban đầu để khởi động delta counter (bỏ kết quả)
        try:
            self._collector.query_direct_exporters()
            logger.debug("[SDNInference] Warm-up: khởi động delta counter")
        except Exception:
            pass

        try:
            while self._running:
                if max_steps is not None and step >= max_steps:
                    print(f"\n  [SDNInference] Đã hoàn thành {max_steps} bước.")
                    break

                # Chờ đúng chu kỳ 10s
                time.sleep(self.interval_sec)

                step += 1

                try:
                    # Bước 1: Thu thập telemetry
                    raw_vec, fault_label, context = self.collect_state()

                    # Bước 2: Chuẩn hóa
                    s_norm = self.preprocess(raw_vec)

                    # Bước 3: Inference (deterministic)
                    action = self.predict(s_norm)

                    # Bước 4: Thực thi hành động
                    exec_result = self._executor.execute(
                        action=action,
                        phi_t=fault_label,
                        context=context,
                    )
                    exec_str = str(exec_result)

                    # Bước 5: Log
                    self._log_decision(
                        step=step,
                        raw_vec=raw_vec,
                        s_norm=s_norm,
                        fault_label=fault_label,
                        action=action,
                        context=context,
                        exec_result_str=exec_str,
                    )

                    logger.debug(
                        "[SDNInference] Step %d | phi=%s | s_norm=%s | a=%d(%s)",
                        step, fault_label,
                        np.round(s_norm, 3),
                        action, ACTION_NAMES.get(action, "?"),
                    )

                except Exception as e:
                    logger.error("[SDNInference] Lỗi step %d: %s", step, e, exc_info=True)
                    print(f"  [ERROR] Step {step:04d}: {e}", flush=True)

        except KeyboardInterrupt:
            print("\n  [SDNInference] Dừng bởi người dùng (Ctrl+C).")
        finally:
            self._running = False
            logger.info("[SDNInference] Tổng bước đã chạy: %d", step)
            print(f"\n  [SDNInference] Tổng bước: {step} | Log → {self.log_path}")

    def stop(self) -> None:
        """Dừng vòng lặp inference từ bên ngoài."""
        self._running = False


# ---------------------------------------------------------------------------
# Utility: Fit và lưu scaler từ CSV (chạy 1 lần offline)
# ---------------------------------------------------------------------------

def save_scaler_from_csv(
    csv_path: str | Path = DEFAULT_CSV_PATH,
    save_path: str | Path = DEFAULT_SCALER_PATH,
) -> None:
    """
    Fit MinMaxScaler trên dataset CSV gốc và lưu ra .joblib.
    Chạy 1 lần trước khi deploy inference.

    Lưu ý: KHÔNG ghi vào CSV gốc, chỉ đọc để fit scaler.
    """
    try:
        import joblib
        import pandas as pd
        from sklearn.preprocessing import MinMaxScaler
    except ImportError:
        raise ImportError("Cần cài: pip install pandas scikit-learn joblib")

    csv_path = Path(csv_path)
    save_path = Path(save_path)

    if not csv_path.exists():
        raise FileNotFoundError(f"Dataset CSV không tồn tại: {csv_path}")

    df = pd.read_csv(csv_path, on_bad_lines="skip")

    # Chuẩn hóa tên cột
    rename_map = {
        "c_cpu": "ccpu", "c_res_mem": "cres_mem", "c_virt_mem": "cvirt_mem",
        "f_sent": "fsent", "f_err": "ferr", "f_conn": "fconn",
        "f_disc": "fdisc", "p_down": "pdown",
    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

    if "data_quality" in df.columns:
        df = df[df["data_quality"] == "OK"]

    missing = [c for c in STATE_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Dataset thiếu cột: {missing}")

    raw = df[STATE_COLUMNS].values.astype(np.float32)
    scaler = MinMaxScaler(feature_range=(0.0, 1.0))
    scaler.fit(raw)

    save_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(scaler, str(save_path))

    print(f"\n  ✅ Scaler đã lưu → {save_path}")
    print(f"  Fit trên {len(raw)} mẫu, {len(STATE_COLUMNS)} chiều")
    print(f"  Columns : {STATE_COLUMNS}")
    print(f"  Min     : {scaler.data_min_.tolist()}")
    print(f"  Max     : {scaler.data_max_.tolist()}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Giai Đoạn 6: Live Inference PPO Agent (CSV-trained, không train online)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Ví dụ:
  # Bước 1 — Fit & lưu scaler (chạy 1 lần):
  python -m ai_engine.ppo_agent.inference --save-scaler

  # Bước 2 — Dry-run (kiểm tra pipeline, không tác động mạng):
  python -m ai_engine.ppo_agent.inference --dry-run

  # Bước 3 — Live inference (tác động mạng thực sự):
  python -m ai_engine.ppo_agent.inference --no-dry-run --faucet-url http://localhost:9302

  # Giới hạn số bước:
  python -m ai_engine.ppo_agent.inference --dry-run --max-steps 20
        """,
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL_PATH,
        help=f"Đường dẫn PPO model (không cần .zip). Mặc định: {DEFAULT_MODEL_PATH}",
    )
    parser.add_argument(
        "--scaler",
        default=DEFAULT_SCALER_PATH,
        help=f"Đường dẫn MinMaxScaler .joblib. Mặc định: {DEFAULT_SCALER_PATH}",
    )
    parser.add_argument(
        "--csv",
        default=DEFAULT_CSV_PATH,
        help=f"Dataset CSV gốc (dùng khi fit scaler). Mặc định: {DEFAULT_CSV_PATH}",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL,
        help=f"Chu kỳ inference (giây). Mặc định: {DEFAULT_INTERVAL}s",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Dry-run: không gọi Faucet thực sự — chỉ log (mặc định: bật)",
    )
    parser.add_argument(
        "--no-dry-run",
        dest="dry_run",
        action="store_false",
        help="Live mode: gọi Faucet API thực sự",
    )
    parser.add_argument(
        "--save-scaler",
        action="store_true",
        help="Fit và lưu scaler từ CSV (chạy 1 lần trước deploy)",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=None,
        help="Số bước tối đa (None = chạy liên tục đến Ctrl+C)",
    )
    parser.add_argument(
        "--faucet-url",
        default="http://localhost:9302",
        help="Faucet REST API URL. Mặc định: http://localhost:9302",
    )
    parser.add_argument(
        "--log",
        default=DEFAULT_LOG_PATH,
        help=f"File log quyết định JSONL. Mặc định: {DEFAULT_LOG_PATH}",
    )
    parser.add_argument(
        "--config",
        default="config/telemetry_config.yaml",
        help="Config telemetry YAML. Mặc định: config/telemetry_config.yaml",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    print("\n" + "=" * 70)
    print("  GIAI ĐOẠN 6: LIVE INFERENCE — PPO Self-Healing Agent")
    print("  Model: ppo_sdn_base_model.zip (CSV-trained, 7/7 PASS Bảng 8)")
    print("  Chế độ: INFERENCE ONLY — không train, không cập nhật trọng số")
    print("=" * 70)

    # ---- Chế độ: lưu scaler ----
    if args.save_scaler:
        print("\n  Đang fit MinMaxScaler từ dataset CSV gốc...")
        save_scaler_from_csv(csv_path=args.csv, save_path=args.scaler)
        print("\n  Xong. Chạy lại với --dry-run để bắt đầu inference.\n")
        sys.exit(0)

    # ---- Chế độ: inference ----
    agent = SDNInference(
        model_path   = args.model,
        scaler_path  = args.scaler,
        csv_path     = args.csv,
        dry_run      = args.dry_run,
        interval_sec = args.interval,
        faucet_api_url = args.faucet_url,
        log_path     = args.log,
        config_path  = args.config,
    )

    print("\n  [1/4] Tải PPO model...")
    agent.load_model()

    print("  [2/4] Tải / fit scaler...")
    agent.load_scaler()

    print("  [3/4] Khởi tạo TelemetryCollector...")
    agent.setup_collector()

    print("  [4/4] Khởi tạo ActionExecutor...")
    agent.setup_executor()

    agent.setup_log()

    print(
        f"\n  ✅ Sẵn sàng!\n"
        f"  Chế độ   : {'DRY-RUN (không tác động mạng)' if args.dry_run else '⚠️  LIVE (tác động mạng thực sự)'}\n"
        f"  Chu kỳ   : {args.interval}s\n"
        f"  Max bước : {args.max_steps or 'Vô hạn (Ctrl+C để dừng)'}\n"
        f"  Faucet   : {args.faucet_url}\n"
        f"  Log      : {args.log}\n"
    )

    agent.run_loop(max_steps=args.max_steps)
