# 一、模型开放范围
为支持本次赛事顺利开展，主办方将向参赛选手开放以下模型能力：

|模型名称|输入支持类型|输出支持类型|上下文长度|最大输出|模型ID（OpenAI协议）|模型ID（Anthropic协议）|
| ---- | ---- | ---- | ---- | ---- | ---- | ---- |
|GLM-5.2|文本|文本|1M tokens|128K tokens|hackathon/v_model/glm-5.2|hackathon/v_model/anthropic-glm-5.2|
|DeepSeek-V4-Pro|文本|文本|1M tokens|384K tokens|hackathon/v_model/deepseek-v4-pro|hackathon/v_model/anthropic-deepseek-v4-pro|
|Qwen3.8-Max|文本、图片、视频|文本|1M tokens|128K tokens|hackathon/v_model/qwen-max|暂未开放|
|AWS Bedrock Nova Pro|文本、图片、视频|文本|300K tokens|10K tokens|hackathon/v_model/nova-pro|hackathon/v_model/nova-pro|
|qwen-audio-3.0-asr-flash|音频|文本| | |hackathon/v_model/qwen-audio-3.0-asr-flash|暂未提供|
|qwen-audio-3.0-tts-flash|文本|音频| | |hackathon/v_model/qwen-audio-3.0-tts-flash|暂未提供|
|Kimi-K3|文本、图片、视频|文本|1M tokens|最大1M tokens（默认128K tokens）|hackathon/v_model/kimi-k3|hackathon/v_model/anthropic-kimi-k3|
|DeepSeek-V4.1-Flash|文本、图片|文本|1M tokens|384K tokens|hackathon/v_model/deepseek-v4.1-flash|hackathon/v_model/anthropic-deepseek-v4-1-flash|
|doubao-seedream-5-0-pro|图片，文本|图片| | |hackathon/v_model/doubao-seedream-5-0-pro| |

---

# 二、使用方式
## 1. Opencode
a. 自行安装好opencode
b. 配置主办方模型和地址，和AI key

配置当前用户的公司ai key和模型，将用户目录下面的 `~/.config/opencode/opencode.json` 替换成下面内容，没有就新建一个：
```json
{
  "$schema": "[https://opencode.ai/config.json](https://opencode.ai/config.json)",
  "plugin": [
  ],
  "model": "v_router-cn/hackathon/v_model/anthropic-glm-5.2",
  "provider": {
    "anker-router": {
      "npm": "@ai-sdk/openai-compatible",
      "options": {
        "baseURL": "[https://ai-router-cn-pub.anker-in.com](https://ai-router-cn-pub.anker-in.com)",
        "apiKey": "这里填写分配的API_KEY（与Claude Code的KEY是同一个）"
      },
      "models": {
        "hackathon/v_model/anthropic-glm-5.2": {
          "id": "hackathon/v_model/anthropic-glm-5.2",
          "name": "anthropic-glm-5.2"
        },
        "hackathon/v_model/glm-5.2": {
          "id": "hackathon/v_model/glm-5.2",
          "name": "glm-5.2"
        },
        "hackathon/v_model/anthropic-deepseek-v4-pro": {
          "id": "hackathon/v_model/anthropic-deepseek-v4-pro",
          "name": "anthropic-deepseek-v4-pro"
        },
        "hackathon/v_model/deepseek-v4-pro": {
          "id": "hackathon/v_model/deepseek-v4-pro",
          "name": "deepseek-v4-pro"
        },
        "hackathon/v_model/qwen-max": {
          "id": "hackathon/v_model/qwen-max",
          "name": "qwen3.8-max"
        }
      }
    }
  }
}
```

## 2. HTTP接口
http接口直接替换请求的模型和参数即可，模型具体参数可以参考glm-5.2，deepseek-v4-pro官网

### curl示例
```bash
curl --location '[https://ai-router-cn-pub.anker-in.com/chat/completions](https://ai-router-cn-pub.anker-in.com/chat/completions)' \
--header 'Authorization: Bearer 替换成具体AI key' \
--header 'Content-Type: application/json' \
--data '{
    "model": "替换为具体模型",
    "messages": [
        {
            "role": "user",
            "content": "你好"
        }
    ],
    "max_tokens": 1024
}'
```

### 多模态调用（图片/音视频）
当模型支持图片输入时（Qwen3.8-Max、AWS Bedrock Nova Pro），调用方式取决于你的接入形态：
- 使用工具（opencode / codex 等）：无需写代码。直接把图片粘贴进对话框，或在提示词里引用图片文件路径，工具会自动读取图片、编码为base64并组装成多模态消息发给模型。
- 直接调用API：需要自行将图片编码为base64，以 `data:{MIME};base64,{数据}` 的 Data URL 形式放进消息的 content 数组。不支持传入公网图片URL，请一律使用base64内联。

> 方式一：通过工具调用（自动处理，无需编码）
> 以 opencode 为例，按前文配置好主办方模型后，直接在对话中粘贴图片即可：
```bash
# 方式一：直接粘贴（推荐）
# 在 opencode 输入框中 Ctrl+V 粘贴剪贴板中的图片，然后输入问题：
# 这张电路板的接线有没有问题？

# 方式二：在提示词中引用本地图片路径
# 请分析 ./screenshots/error.png 里的报错信息，并给出修复方案。
# 工具会自动完成: 读取图片 -> base64 编码 -> 组装多模态消息 -> 调用模型
```
> codex、Claude Code 等工具同理，均支持粘贴图片或引用图片路径，无需手动处理base64。

### 方式二：直接调用API - 图片（OpenAI协议）
适用于 `hackathon/v_model/qwen-max`、`hackathon/v_model/nova-pro` 等不带 anthropic- 前缀的模型。

**curl**
```bash
# 1) 先把图片编码为base64 (macOS 用 base64 -i, Linux 用 base64 -w 0)
IMG_B64=$(base64 -i ./test.png | tr -d '\n')
# 2) 以 data URL 形式内联到 content 数组
curl --location '[https://ai-router-cn-pub.anker-in.com/chat/completions](https://ai-router-cn-pub.anker-in.com/chat/completions)' \
--header 'Authorization: Bearer 替换成具体AI key' \
--header 'Content-Type: application/json' \
--data "{
\"model\": \"hackathon/v_model/qwen-max\",
\"messages\": [
    {
        \"role\": \"user\",
        \"content\": [
            {
                \"type\": \"image_url\",
                \"image_url\": {\"url\": \"data:image/png;base64,${IMG_B64}\"}
            },
            {\"type\": \"text\", \"text\": \"这张图里有什么?\"}
        ]
    }
],
\"max_tokens\": 1024
}"
```

**Python**
```python
import base64
from openai import OpenAI

def encode_image(path: str) -> str:
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")

client = OpenAI(
    base_url="[https://ai-router-cn-pub.anker-in.com/v1](https://ai-router-cn-pub.anker-in.com/v1)",
    api_key="替换成具体AI key",
)

resp = client.chat.completions.create(
    model="hackathon/v_model/qwen-max",
    messages=[{
        "role": "user",
        "content": [
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{encode_image('./test.png')}"}
            },
            {"type": "text", "text": "这张图里有什么?"},
        ],
    }],
    max_tokens=1024,
)
print(resp.choices[0].message.content)
```

### 方式三：直接调用API - 图片（Anthropic协议）
适用于 `hackathon/v_model/anthropic-glm-5.2`、`hackathon/v_model/anthropic-deepseek-v4-pro` 等带 anthropic- 前缀的模型。
> 注意：这两个模型本身为纯文本模型，接口能正常接收图片字段但不会做视觉理解；如需图片理解请使用 Qwen3.8-Max 或 AWS Bedrock Nova Pro。

**curl**
```bash
IMG_B64=$(base64 -i ./test.png | tr -d '\n')
curl --location '[https://ai-router-cn-pub.anker-in.com/messages](https://ai-router-cn-pub.anker-in.com/messages)' \
--header 'Authorization: Bearer xxx' \
--header 'anthropic-version: 2023-06-01' \
--header 'Content-Type: application/json' \
--data "{
\"model\": \"hackathon/v_model/anthropic-deepseek-v4-pro\",
\"max_tokens\": 1024,
\"messages\": [
    {
        \"role\": \"user\",
        \"content\": [
            {
                \"type\": \"image\",
                \"source\": {
                    \"type\": \"base64\",
                    \"media_type\": \"image/png\",
                    \"data\": \"${IMG_B64}\"
                }
            },
            {\"type\": \"text\", \"text\": \"这张图里有什么?\" }
        ]
    }
]
}"
```

**Python（anthropic SDK）**
```python
import base64
from anthropic import Anthropic

with open("./test.png", "rb") as f:
    img_b64 = base64.b64encode(f.read()).decode("utf-8")

client = Anthropic(
    base_url="[https://ai-router-cn-pub.anker-in.com](https://ai-router-cn-pub.anker-in.com)",
    api_key="替换成具体AI key",
)

resp = client.messages.create(
    model="hackathon/v_model/anthropic-deepseek-v4-pro",
    max_tokens=1024,
    messages=[{
        "role": "user",
        "content": [
            {
                "type": "image",
                "source": {"type": "base64", "media_type": "image/png", "data": img_b64},
            },
            {"type": "text", "text": "这张图里有什么?"},
        ],
    }],
)
print(resp.content)
```

## 豆包doubao-seedream-5-0-pro
doubao-seedream-5-0-pro API调用格式如下：
```bash
#文生图
curl -X POST [https://ai-router-cn-pub.anker-in.com/v1/images/generations](https://ai-router-cn-pub.anker-in.com/v1/images/generations) \
-H "Content-Type: application/json" \
-H "Authorization: Bearer sk-xx" \
-d '{
"model": "doubao-seedream-5-0-pro-260628",
"prompt": "星际穿越，黑洞，黑洞里冲出一辆支离破碎的复古列车，抢视觉冲击力，电影大片，末日既视感,",
"response_format": "url",
"size": "2K",
"stream": false,
"watermark": true
}'

#图生图
curl --location '[https://ai-router-cn-pub.anker-in.com/v1/images/generations](https://ai-router-cn-pub.anker-in.com/v1/images/generations)' \
--header 'Authorization: Bearer sk-xx' \
--header 'Content-Type: application/json' \
--data '{
"model": "hackathon/v_model/doubao-seedream-5-0-pro",
"prompt": "生成狗狗趴在草地上的近景画面",
"image": "[https://ark-project.tos-cn-beijing.volces.com/doc_image/seedream4_imageToim](https://ark-project.tos-cn-beijing.volces.com/doc_image/seedream4_imageToim)",
"response_format": "url",
"size": "2K",
"stream": false,
"watermark": true
}'
```
> 返回图片url

**返回JSON示例**
```json
{
  "created": 1789897409,
  "model": "doubao-seedream-5-0-pro-260628",
  "data": [
    {
      "url": "[https://ark-acg-cn-beijing.tos-cn-beijing.volces.com/doubao-seedream](https://ark-acg-cn-beijing.tos-cn-beijing.volces.com/doubao-seedream)",
      "index": 0
    }
  ],
  "size": "2K",
  "usage": {
    "total_tokens": 16539,
    "output_tokens": 16539
  },
  "extra_fields": {
    "request_type": "image_generation",
    "routing_info": {
      "provider": "volcano_image",
      "model": "doubao-seedream-5-0-pro-260628",
      "key": "volcano_key_img",
      "resolved_key_alias": {
        "model_id": "doubao-seedream-5-0-pro-260628"
      }
    },
    "provider": "volcano_image",
    "original_model_requested": "hackathon/v_model/doubao-seedream-5-0-pro",
    "resolved_model_used": "doubao-seedream-5-0-pro-260628",
    "latency": 73769,
    "chunk_index": 0,
    "provider_response_headers": {
      "X-Client-Request-Id": "unknown-20260920174215-LqCQrY",
      "X-Envoy-Upstream-Service-Time": "73728",
      "X-Request-Id": "0217898973359893749365b55318faa75db47eb4778acb3c45b99"
    }
  }
}
```

## 方式四：音视频
- 通过工具调用：opencode / codex 等工具对音视频的自动处理能力有限，通常只支持图片。音视频建议先在本地抽帧为图片，再按上面的图片方式传入。
- 通过 API 调用：AWS Bedrock Nova Pro 官方支持视频理解（image_url 字段，可传 `data:video/mp4;base64,...`，或者视频url，请求返回实例如下：

**传url**
```bash
#请求
curl --location '[https://ai-router-cn-pub.anker-in.com/chat/completions](https://ai-router-cn-pub.anker-in.com/chat/completions)' \
--header 'Authorization: Bearer sk-xxx' \
--header 'Content-Type: application/json' \
--data '{
    "model": "hackathon/v_model/nova-pro",
    "max_tokens": 1024,
    "messages": [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "详细描述这个视频中发生了什么，按时间线总结要点。用中文描述"},
                {"type": "image_url", "image_url": {"url": "[https://help-static-aliyun-doc.aliy](https://help-static-aliyun-doc.aliy)"}}
            ]
        }
    ]
}'

#返回
{
  "id": "chatcmpl-404d80d1-f6a4-4fbc-aa5f-8ce838b34741",
  "created": 1789962700,
  "model": "bedrock/us.amazon.nova-pro:0",
  "object": "chat.completion",
  "choices": {
    {
      "finish_reason": "stop",
      "index": 0,
      "message": {
        "content": "在视频中，我们看到了一位年轻女性。她有着短发，穿着一件粉色的毛衣和一条白",
        "role": "assistant"
      }
    }
  },
  "usage": {
    "completion_tokens": 126,
    "prompt_tokens": 4099,
    "total_tokens": 4225,
    "completion_tokens_details": {
      "reasoning_tokens": 0
    },
    "prompt_tokens_details": {
      "cached_tokens": 0,
      "text_tokens": 4099,
      "cache_creation_tokens": 0,
      "cache_read_input_tokens": 0
    },
    "cache_creation_input_tokens": 0,
  }
}
```

**传base64**
需要将本地文件转成base64，但是视频文件一般都比较大建议使用url传递的方式，测试文件：
```bash
#请求
curl --location '[https://ai-router-cn-pub.anker-in.com/chat/completions](https://ai-router-cn-pub.anker-in.com/chat/completions)' \
--header 'Authorization: Bearer sk-xxx' \
--header 'Content-Type: application/json' \
--data '{
    "model": "hackathon/v_model/nova-pro",
    "max_tokens": 1024,
    "messages": [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "详细描述这个视频中发生了什么，按时间线总结要点。用中文描述"},
                {"type": "image_url", "image_url": {"url": "data:video/mp4;base64,xxxx"}}
            ]
        }
    ]
}'
```

```markdown
# 语音合成大模型
对于语音合成大模型qwen-audio-3.0-tts-flash当前只支持http方式调用，请求方式如下，具体参数参考官网:
[https://help.aliyun.com/zh/model-studio/cosyvoice-tts-http-api?spm=a2c4g.11186623.help-menu-2400256.d_2_5_1_3_0.d7182235YMFvYq](https://help.aliyun.com/zh/model-studio/cosyvoice-tts-http-api?spm=a2c4g.11186623.help-menu-2400256.d_2_5_1_3_0.d7182235YMFvYq)

代码块
```bash
curl --location '[https://ai-router-cn-pub.anker-in.com/openai_passthrough/services/audio/tts/SpeechSynthesizer](https://ai-router-cn-pub.anker-in.com/openai_passthrough/services/audio/tts/SpeechSynthesizer)' \
--header 'Authorization: Bearer sk-xx' \
--header 'Content-Type: application/json' \
--header 'x-model-provider: dashscope_audio' \
--data '{
  "model": "hackathon/v_model/qwen-audio-3.0-tts-flash",
  "input": {
    "text": "我家的后面有一个很大的花园。",
    "voice": "longanhuan_v3.6",
    "format": "wav",
    "sample_rate": 24000
  }
}'
```

返回音频url:
```json
{
  "output": {
    "audio": {
      "data": "",
      "id": "audio_df34a11c-08d6-9e9f-9686-8365bc6c7c5b",
      "expires_at": 1789885257,
      "url": "shturl.cc/9PHT3orjuVTBK9YGiq2gcUIC2sZ72XYccyWji4Ll20UdH9docvrWDyMQekGRz6BGSgwkQDAdMlWUI89nYWW"
    },
    "finish_reason": "stop"
  },
  "usage": {
    "characters": 27
  },
  "request_id": "df34a11c-08d6-9e9f-9686-8365bc6c7c5b"
}
```

---

# 语音识别大模型
对于语音合成大模型qwen-audio-3.0-asr-flash当前只支持http方式调用，请求方式如下，具体参数参考官网:
[https://help.aliyun.com/zh/model-studio/fun-asr-flash-recorded-speech-recognition-http-api?spm=a2c4g.11186623.help-menu-2400256.d_2_5_0_4_0.1f0424edugh207](https://help.aliyun.com/zh/model-studio/fun-asr-flash-recorded-speech-recognition-http-api?spm=a2c4g.11186623.help-menu-2400256.d_2_5_0_4_0.1f0424edugh207)

代码块
```bash
curl --location '[https://ai-router-cn-pub.anker-in.com/openai_passthrough/services/aigc/multimodal-generation/generate](https://ai-router-cn-pub.anker-in.com/openai_passthrough/services/aigc/multimodal-generation/generate)' \
--header 'Authorization: Bearer sk-xx' \
--header 'Content-Type: application/json' \
--header 'x-model-provider: dashscope_audio' \
--data '{
  "model": "hackathon/v_model/qwen-audio-3.0-asr-flash",
  "input": {
    "messages": [
      {
        "role": "user",
        "content": [
          {
            "type": "input_audio",
            "input_audio": {
              "data": "[https://dashscope.oss-cn-beijing.aliyuncs.com/audios/welcome.mp3](https://dashscope.oss-cn-beijing.aliyuncs.com/audios/welcome.mp3)"
            }
          }
        ]
      }
    ]
  },
  "parameters": {
    "format": "wav",
    "sample_rate": "16000"
  }
}'
```

返回:
```json
{
  "sentence": {
    "sentence_id": 1,
    "begin_time": 168,
    "end_time": 1698,
    "text": "欢迎使用阿里云。",
    "channel_id": 0,
    "speaker_id": null,
    "sentence_end": true,
    "words": [
      {
        "begin_time": 160,
        "end_time": 528,
        "text": "欢迎",
        "punctuation": "",
        "fixed": true,
        "speaker_id": null
      },
      {
        "begin_time": 528,
        "end_time": 888,
        "text": "使用",
        "punctuation": "",
        "fixed": true,
        "speaker_id": null
      },
      {
        "begin_time": 880,
        "end_time": 1698,
        "text": "阿里云",
        "punctuation": "。",
        "fixed": true,
        "speaker_id": null
      }
    ]
  },
  "text": "欢迎使用阿里云。",
  "request_id": "4792b26d-82cf-9f5e-ac27-77da28d37e1c",
  "output": {
    "sentence": {
      "sentence_id": 1,
      "begin_time": 160,
      "end_time": 1698,
      "text": "欢迎使用阿里云。",
      "channel_id": 0,
      "speaker_id": null,
      "sentence_end": true,
      "words": [
        {
          "begin_time": 160,
          "end_time": 528,
          "text": "欢迎",
          "punctuation": "",
          "fixed": true,
          "speaker_id": null
        },
        {
          "begin_time": 528,
          "end_time": 888,
          "text": "使用",
          "punctuation": "",
          "fixed": true,
          "speaker_id": null
        },
        {
          "begin_time": 880,
          "end_time": 1698,
          "text": "阿里云",
          "punctuation": "。",
          "fixed": true,
          "speaker_id": null
        }
      ]
    },
    "text": "欢迎使用阿里云。",
    "request_id": "4792b26d-82cf-9f5e-ac27-77da28d37e1c"
  },
  "usage": {
    "duration": 2
  }
}
```

```markdown
## 方式五：语音TTS & ASR（qwen‑audio‑3.0）
### 语音合成大模型 qwen‑audio‑3.0‑tts‑flash
对于语音合成大模型qwen‑audio‑3.0‑tts‑flash当前只支持http方式调用，请求方式如下，具体参数参考官网:
[https://help.aliyun.com/zh/model-studio/cosyvoice-tts-http-api?spm=a2c4g.11186623.help-menu-2400256.d_2_5_1_3_0.d7182235YMFvYq](https://help.aliyun.com/zh/model-studio/cosyvoice-tts-http-api?spm=a2c4g.11186623.help-menu-2400256.d_2_5_1_3_0.d7182235YMFvYq)

```bash
curl --location '[https://ai-router-cn-pub.anker-in.com/openai_passthrough/services/audio/tts/SpeechSynthesizer](https://ai-router-cn-pub.anker-in.com/openai_passthrough/services/audio/tts/SpeechSynthesizer)' \
--header 'Authorization: Bearer sk-xx' \
--header 'Content-Type: application/json' \
--header 'x-model-provider: dashscope_audio' \
--data '{
  "model": "hackathon/v_model/qwen-audio-3.0-tts-flash",
  "input": {
    "text": "我家的后面有一个很大的花园。",
    "voice": "longanhuan_v3.6",
    "format": "wav",
    "sample_rate": 24000
  }
}'
```

返回音频url:
```json
{
  "output": {
    "audio": {
      "data": "",
      "id": "audio_df34a11c-08d6-9e9f-9686-8365bc6c7c5b",
      "expires_at": 1789885257,
      "url": "shturl.cc/OlQJcKyN7Xmlkm8W4wG0bo1PebO0pVPINBfb1zCCyneO9mXlVxFfdIb6pRbPIfiGQV3W0zH6mI4e8xUHySj"
    },
    "finish_reason": "stop"
  },
  "usage": {
    "characters": 27
  },
  "request_id": "df34a11c-08d6-9e9f-9686-8365bc6c7c5b"
}
```

---

### 语音识别大模型 qwen‑audio‑3.0‑asr‑flash
对于语音识别大模型qwen-audio-3.0-asr-flash当前只支持http方式调用，请求方式如下，具体参数参考官网:
[https://help.aliyun.com/zh/model-studio/fun-asr-flash-recorded-speech-recognition-http-api?spm=a2c4g.11186623.help-menu-2400256.d_2_5_0_4_0.1f0424edugh207](https://help.aliyun.com/zh/model-studio/fun-asr-flash-recorded-speech-recognition-http-api?spm=a2c4g.11186623.help-menu-2400256.d_2_5_0_4_0.1f0424edugh207)

```bash
curl --location '[https://ai-router-cn-pub.anker-in.com/openai_passthrough/services/aigc/multimodal-generation/generate](https://ai-router-cn-pub.anker-in.com/openai_passthrough/services/aigc/multimodal-generation/generate)' \
--header 'Authorization: Bearer sk-xx' \
--header 'Content-Type: application/json' \
--header 'x-model-provider: dashscope_audio' \
--data '{
  "model": "hackathon/v_model/qwen-audio-3.0-asr-flash",
  "input": {
    "messages": [
      {
        "role": "user",
        "content": [
          {
            "type": "input_audio",
            "input_audio": {
              "data": "[https://dashscope.oss-cn-beijing.aliyuncs.com/audios/welcome.mp3](https://dashscope.oss-cn-beijing.aliyuncs.com/audios/welcome.mp3)"
            }
          }
        ]
      }
    ]
  },
  "parameters": {
    "format": "wav",
    "sample_rate": "16000"
  }
}'
```

返回:
```json
{
  "sentence": {
    "sentence_id": 1,
    "begin_time": 168,
    "end_time": 1698,
    "text": "欢迎使用阿里云。",
    "channel_id": 0,
    "speaker_id": null,
    "sentence_end": true,
    "words": [
      {
        "begin_time": 160,
        "end_time": 528,
        "text": "欢迎",
        "punctuation": "",
        "fixed": true,
        "speaker_id": null
      },
      {
        "begin_time": 528,
        "end_time": 888,
        "text": "使用",
        "punctuation": "",
        "fixed": true,
        "speaker_id": null
      },
      {
        "begin_time": 880,
        "end_time": 1698,
        "text": "阿里云",
        "punctuation": "。",
        "fixed": true,
        "speaker_id": null
      }
    ]
  },
  "text": "欢迎使用阿里云。",
  "request_id": "4792b26d-82cf-9f5e-ac27-77da28d37e1c",
  "output": {
    "sentence": {
      "sentence_id": 1,
      "begin_time": 160,
      "end_time": 1698,
      "text": "欢迎使用阿里云。",
      "channel_id": 0,
      "speaker_id": null,
      "sentence_end": true,
      "words": [
        {
          "begin_time": 160,
          "end_time": 528,
          "text": "欢迎",
          "punctuation": "",
          "fixed": true,
          "speaker_id": null
        },
        {
          "begin_time": 528,
          "end_time": 888,
          "text": "使用",
          "punctuation": "",
          "fixed": true,
          "speaker_id": null
        },
        {
          "begin_time": 880,
          "end_time": 1698,
          "text": "阿里云",
          "punctuation": "。",
          "fixed": true,
          "speaker_id": null
        }
      ]
    },
    "text": "欢迎使用阿里云。",
    "request_id": "4792b26d-82cf-9f5e-ac27-77da28d37e1c"
  },
  "usage": {
    "duration": 2
  }
}
```
```

