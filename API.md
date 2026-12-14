# HubRelay Core v1

运行 hubrelay core 或独立的 hubrelay-core，默认绑定 127.0.0.1 的随机端口，可用 --port 和 --folder 指定端口和默认输出位置。用 --events 从首行 JSON 的 url 和 secret 读取地址和一次性进程密钥。不要记录启动行。GUI 版本用 hubrelay ui --open 启动同源页面，连接密钥只在 URL fragment 交给页面。CLI 仍可直接使用 --events。

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | /v1/info | 核心版本、默认目录和能力 |
| GET | /v1/jobs | 最近 32 个内存任务 |
| POST | /v1/jobs | 建立任务，返回 202 和 id |
| GET | /v1/jobs/ID | 进度、来源、最后事件、错误或完整结果 |
| DELETE | /v1/jobs/ID | 中断任务，重新提交同样的任务会复用已有分块 |

所有 API 请求均须发送 Authorization 头，内容为 Bearer 加空格和密钥。POST 使用 application/json，最多 64 KiB。仅允许本机同源页面及携带密钥的本地程序。该密钥可发起本机文件操作，只交给可信前端。服务端不接受任意命令行。任务在独立进程执行，最多 8 个并发任务。

示例请求体如下。

```json
{"action":"pull","repo":"Qwen/DeepPlanning","options":{"kind":"dataset","file":"database_level3.tar.gz","out":"sample","jobs":3}}
```

```json
{"action":"mirror","operation":"primary","value":"https://mirror.example.org"}
```

设置命令支持 status、login、logout、mirror、peer。login 使用 platform、token、keychain 字段，Token 只进子进程标准输入。不要在客户端保存请求体。查询签名引导记录使用 mirror / discover。文件命令支持 inspect、pull、check、download、import、share，options 使用 CLI 去掉前导双横线的参数名，重复选项使用数组。station、router 和 release 仅通过本机 CLI 启动。

返回状态有 running、stopping、failed、cancelled 和 complete。进度不构成完整性保证，完成后读取 result.alignment 与 result.source_bytes。镜像标签对应 result.mirrors，续传字节标为 resumed，丢弃的副本不计入。不要把 SDK 下载或见证签名展示成官方双源验证。
