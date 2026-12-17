# 环境与恢复

## 本机已验证

- Windows，工作根：`F:\dsh\handwriting-replica`；账户 Skill：`C:\Users\lenovo\.dsh\skills\handwriting-replica`（安装版含同一 `.venv`）。
- 系统默认 `F:\python\python.exe` 为 Python 3.15；RapidOCR 的 ONNX Runtime/opencv 等在 3.15 没有可用轮子（PaddlePaddle 也无法安装）。不要硬装。
- 已用 `uv==0.13.17` 引导 CPython **3.12.16** 到本目录 `.venv`。依赖精确版本见 `requirements.txt`（uv pip freeze）。
- 已实际运行 RapidOCR 3.10.1 PP-OCRv5-Server（~84MB det + ~81MB rec，另有 cls）；模型缓存在 `.venv/Lib/site-packages/rapidocr/models`。安装版随 `.venv` 一起复制，不依赖联网。
- **v2不可见印刷字体**：`C:\Windows\Fonts\STXINGKA.TTF`、`simkai.ttf`、`STFANGSO.TTF` 不再用于任何页面可见字（旧版v1已归档）；v2需要 `assets\stroke_structure\personal_stroke_medians.json.gz`（公开笔画中心线先验，含许可说明）。缺此资源时生成会抛未解决错误，不会回退印刷字体。

## 重建环境（仅环境损坏时）

```powershell
cd F:\dsh\handwriting-replica
python -m pip install uv                 # 由系统Python运行
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.\.venv\Scripts\python.exe scripts\hwr.py doctor
```

如果完全搬离本机，第一次 RapidOCR 初始化会尝试从 ModelScope 下载模型。首次初始化约需数秒到十余秒；没有网络时请从已有缓存的 RapidOCR models 目录复制模型文件。

## 运行时诊断

```powershell
.\run.cmd doctor
.\run.cmd status
```

- `doctor` 检查 cv2/numpy/PIL/scipy/rapidocr/onnxruntime/skimage/reportlab/fitz、笔画结构资产、9张原图、档案；`ok:true` 才可运行。字体存在只供报告标签图使用，不属于成品字迹。
- 系统 Python 直接运行 `python scripts\hwr.py ...` 时，`common.ensure_runtime()` 会自动用 `.venv\Scripts\python.exe` re-exec；`run.cmd` 更直接。
- 若 PowerShell 把 RapidOCR 的 INFO stderr 当错误显示：这是日志不是失败；判断退出码/输出JSON/文件。`run.cmd` 已设 UTF-8。
- 重跑流水线约需：OCR 自检/清洗 ~110秒（3313候选），单页生成与校验 ~10–20秒，长文3页另加。
