اتفاقاً با خیال راحت چند گزینهٔ مشخص از NVIDIA پیشنهاد می‌دهم. برای بات‌های ترجمه این مدل‌ها را بررسی کن:

## **گزینه‌های تخصصی ترجمه**

[NVIDIA Riva - NVIDIA Docs](https://images.openai.com/static-rsc-4/3Rr-K4FxggrdXWiFFXLIxw5ulwamcqcpUct4Q7rxeGLmLjOiVx-vnyeeW-GRn9vEr6C0R-1ucEHH5UTsE9qdZQmAkpyCpWmTNs5cHeBwzHBuQfn_vN9oNhpUJLtMMuTnEqLo_OYRMOkIWnA9gKFa1DKpN_A72gpWwqGcAMmJXYU?purpose=inline)

**۱.&#x20;**`nvidia/riva-translate-4b-instruct-v2`

اولویت اول من

مدل تخصصی ترجمهٔ عصبی، با پشتیبانی از ترجمهٔ جمله و سند و ۳۷ زبان.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://build.nvidia.com\&sz=32)

NVIDIA NIM



[Translation Overview — NVIDIA Riva](https://images.openai.com/static-rsc-4/bX-OF2j1s6rE6GuR7PyTzhJC9XvmlUigph5j2NM1JFk6XY3F_jk3Wv4_NniWfxSxV6i_UxYm1SRvqbhyUhj9dLrYV8ZJMiY8edDGRdjEp3mQcyvHoSZrDPQOQHhcWwkMbRRlJPbjCyeW9KIcL0neRzuZgE9g9tDnkOdgHlUS7MM?purpose=inline)

**۲.&#x20;**`nvidia/riva-translate-1.6b`

مدل تخصصی ترجمهٔ چندزبانه، مناسب برای مقایسه با نسخهٔ 4B.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://build.nvidia.com\&sz=32)

NVIDIA NIM



[NVIDIA On-Demand](https://images.openai.com/static-rsc-4/PlAxHuFxOE4tz1546DVDjmFCcs-HpjzE195cmn2srEdv95uJbGJtfAoSYLprlssTaG26KInVY7AoHX3kM--HBtyzdpZDje4qwNOV8qpuQ5GJTZ6P7fpRwbHLgmKLpLPGOa-MpESZoQRrSIgqTqmRTk1Xk1i1Tnx8gxhD-t02RzY?purpose=inline)

**۳.&#x20;**`nvidia/megatron-1b-nmt`

مدل تخصصی Neural Machine Translation؛ گزینهٔ سوم برای آزمایش.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://build.nvidia.com\&sz=32)

Try NVIDIA NIM APIs



## **گزینه‌های LLM برای ترجمهٔ باکیفیت و متن‌های پیچیده**

این‌ها مترجم تخصصی نیستند، اما برای ترجمهٔ متون ادبی، فنی و طولانی ارزش آزمایش دارند:

- `qwen/qwen4-35b-a3b`
- `mistralai/mistral-large-4-1t-a52b`
- `nvidia/nemotron-3-ultra-550b-a55b`
- `nvidia/nemotron-3.5-super-vl-120b-a12b`

## **پیشنهاد من برای دو بات**

اگر بخواهم همین الان دو انتخاب برای آزمایش اولیه بدهم:

```python
FIXED_BOT_MODELS = {
    "bot1": "nvidia/riva-translate-4b-instruct-v2",
    "bot2": "qwen/qwen4-35b-a3b",
}
```

البته یک نکتهٔ مهم: در فهرست زبان‌های رسمی Riva 4B، فارسی ذکر نشده است. بنابراین برای ترجمهٔ فارسی نباید بدون آزمایش آن را برنده اعلام کنیم.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://build.nvidia.com\&sz=32)

NVIDIA NIM



**من شخصاً دوست دارم Riva را حتماً امتحان کنیم؛ چون مدل واقعاً برای ترجمه ساخته شده، نه اینکه صرفاً یک LLM عمومی باشد.** برای بات دوم هم Qwen4 انتخاب جذابی است.
