"""只返回模型的直接预测。不要根据第三方工具的导出文件名猜测声部。"""

import os
import platform
import sys

from ...core.protocol import UserError
from ...paths import MODELS
from .model import CHECKPOINT, CONFIG, verify


def backend() -> str:
    default = "mlx" if sys.platform == "darwin" and platform.machine() == "arm64" else "cpu"
    name = os.environ.get("STUDIO_BACKEND", default)
    if name not in {"mlx", "cpu"}:
        raise UserError("分离后端配置无效。")
    return name


def _cpu_predictor(config, weights):
    import torch
    from bs_roformer import BSRoformer

    torch.set_num_threads(min(6, os.cpu_count() or 1))
    params = dict(config["model"])
    if params.pop("linear_transformer_depth") != 0:
        raise UserError("此模型需要另一版网络结构。")
    model = BSRoformer(**params)
    model.load_state_dict(weights, strict=True)
    model.eval()

    @torch.inference_mode()
    def predict(chunk):
        return model(torch.from_numpy(chunk.T.copy())[None])[0].numpy().T

    return predict


def _mlx_predictor(config, weights):
    import mlx.core as mx
    import numpy as np

    os.environ["MLX_ENABLE_AMP"] = "0"
    from mlx_audio_separator.separator.models.roformer.loader import (
        convert_torch_to_mlx_weights,
        create_bs_roformer_mlx,
    )

    model = create_bs_roformer_mlx(config)
    model.load_weights(list(convert_torch_to_mlx_weights(weights).items()), strict=True)
    model.eval()
    mx.eval(model.parameters())

    def predict(chunk):
        return np.asarray(model(mx.array(chunk.T[None]))[0]).T

    return predict


def load_predictor(name: str):
    import torch
    import yaml

    verify()
    cfg = yaml.full_load((MODELS / CONFIG).read_text(encoding="utf-8"))
    if (
        cfg["training"]["target_instrument"] != "other"
        or cfg["model"]["num_stems"] != 1
        or cfg["audio"]["sample_rate"] != 44100
    ):
        raise UserError("当前模型的预测目标与伴奏契约不符。")
    weights = torch.load(MODELS / CHECKPOINT, map_location="cpu", weights_only=True)
    create = _mlx_predictor if name == "mlx" else _cpu_predictor
    return cfg, create(cfg, weights)


def infer(mix, config, predict, report):
    """复用旧版的 4 秒步进、单批、Hamming 重叠相加，末窗贴齐尾部。"""
    import numpy as np

    rate = config["audio"]["sample_rate"]
    hop = config["model"]["stft_hop_length"]
    frames = 256 if len(mix) < 10 * rate else config["inference"]["dim_t"]
    width = min((frames - 1) * hop, len(mix))
    end = len(mix) - width
    starts = [*range(0, end, min(width, 4 * rate)), end]
    window = np.hamming(width).astype("float32")[:, None]
    result = np.zeros_like(mix)
    weight = np.zeros((len(mix), 1), dtype="float32")
    for index, start in enumerate(starts, 1):
        region = slice(start, start + width)
        # PyTorch 的 istft 在非整 hop 输入时可能少返回末尾数百帧。
        block = mix[region]
        pad = -len(block) % hop
        if pad:
            block = np.pad(block, ((0, pad), (0, 0)), mode="reflect")
        direct = predict(block)[:width]
        if direct.shape != mix[region].shape or not np.isfinite(direct).all():
            raise UserError("模型返回了异常的采样数或无效采样。")
        result[region] += direct * window
        weight[region] += window
        report(0.1 + 0.78 * index / len(starts), f"正在分离第 {index} / {len(starts)} 段")
    result /= weight
    return result
