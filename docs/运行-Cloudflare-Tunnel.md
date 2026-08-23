# Cloudflare Tunnel · Part 5A

1. 在 Cloudflare Zero Trust 创建 Tunnel，入口指向本机 8000 端口。
2. 为公开域名绑定 Access Application，只允许明确列入策略的邮箱。
3. Access 会话最长设为 8 小时，并启用 One-time PIN 或组织身份提供商。
4. 将 Tunnel token 仅写入本机 .env；仓库只保留占位符。
5. 服务端启用 Cloudflare Access 信任开关并配置邮箱白名单。

本轮严格不提供登录写接口。公网会话过期由 Cloudflare Access 执行；本机回退
使用 HTTP Basic，每次请求均重新认证。生产环境不得绕过 Tunnel 暴露 8000 端口。
