"""TimesFM 2.5 (Apache-2.0 weights) adapter. Uses official pretrained weights with auto-download and caching."""
from pathlib import Path
from typing import Optional

_MODEL_CACHE = {}


def predict(values: list[float], horizon: int, checkpoint: Optional[str] = None, covariates=None) -> list[float]:
    if horizon == 0:
        return []
    import numpy as np
    import torch
    import timesfm

    device = "cuda" if torch.cuda.is_available() else "cpu"
    if checkpoint is not None:
        if not Path(checkpoint).exists():
            raise FileNotFoundError(f"TimesFM 체크포인트 경로가 존재하지 않습니다: {checkpoint}")
        model_id_or_path = str(checkpoint)
    else:
        model_id_or_path = "google/timesfm-2.5-200m-pytorch"

    max_h = max(128, ((horizon + 127) // 128) * 128)
    cache_key = (model_id_or_path, device, max_h, bool(covariates))

    if cache_key not in _MODEL_CACHE:
        try:
            model = timesfm.TimesFM_2p5_200M_torch.from_pretrained(model_id_or_path)
            model.compile(timesfm.ForecastConfig(
                max_context=1024,
                max_horizon=max_h,
                normalize_inputs=True,
                use_continuous_quantile_head=True,
                return_backcast=bool(covariates),
            ))
            if device == "cuda" and hasattr(model, "model"):
                model.model.to("cuda")
            _MODEL_CACHE[cache_key] = model
        except Exception as exc:
            raise RuntimeError(f"TimesFM 모델 로딩 실패 ({model_id_or_path}, device={device}): {exc}") from exc

    model = _MODEL_CACHE[cache_key]

    try:
        inputs = [np.asarray(values[-1024:], dtype=np.float32)]
        if covariates:
            dynamic = {k:[list(v[-1024:])+list(covariates['future'][k])] for k,v in covariates['past'].items()}
            point, _ = model.forecast_with_covariates(inputs=inputs,dynamic_numerical_covariates=dynamic,
                xreg_mode='xreg + timesfm',ridge=1.0,force_on_cpu=(device != "cuda"))
        else:
            point, _ = model.forecast(horizon=horizon, inputs=inputs)
        return [float(x) for x in point[0][:horizon].tolist()]
    except Exception as exc:
        raise RuntimeError(f"TimesFM 추론 실행 오류: {exc}") from exc
