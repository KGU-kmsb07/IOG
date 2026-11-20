"""Chronos-2 pretrained model adapter. Uses official pretrained weights with auto-download and caching."""
from pathlib import Path
from typing import Optional

_PIPELINE_CACHE = {}


def predict(values: list[float], horizon: int, checkpoint: Optional[str] = None, covariates=None) -> list[float]:
    if horizon == 0:
        return []
    import torch
    from chronos import Chronos2Pipeline

    device = "cuda" if torch.cuda.is_available() else "cpu"
    if checkpoint is not None:
        if not Path(checkpoint).exists():
            raise FileNotFoundError(f"Chronos-2 체크포인트 경로가 존재하지 않습니다: {checkpoint}")
        model_id_or_path = str(checkpoint)
    else:
        model_id_or_path = "amazon/chronos-2"

    cache_key = (model_id_or_path, device)

    if cache_key not in _PIPELINE_CACHE:
        try:
            _PIPELINE_CACHE[cache_key] = Chronos2Pipeline.from_pretrained(
                model_id_or_path,
                device_map=device,
            )
        except Exception as exc:
            raise RuntimeError(f"Chronos-2 모델 로딩 실패 ({model_id_or_path}, device={device}): {exc}") from exc

    pipeline = _PIPELINE_CACHE[cache_key]

    try:
        context = torch.tensor(values, dtype=torch.float32)
        inputs = context
        if covariates:
            inputs = {'target':context,
                      'past_covariates':{k:torch.tensor(v,dtype=torch.float32) for k,v in covariates['past'].items()},
                      'future_covariates':{k:torch.tensor(v,dtype=torch.float32) for k,v in covariates['future'].items()
                                           if k in ('dow_sin','dow_cos','month_sin','month_cos')}}
        _, point = pipeline.predict_quantiles(
            [inputs],
            prediction_length=horizon,
            quantile_levels=[0.1, 0.5, 0.9],
        )
        # Quantiles: (n_variates, horizon, n_quantiles); point is the median (n_variates, horizon).
        return [float(x) for x in point[0][0].detach().cpu().tolist()]
    except Exception as exc:
        raise RuntimeError(f"Chronos-2 추론 실행 오류: {exc}") from exc
