# X (@Saiki_Supadari) 发推监控 -> Bark 推送

基于 Python (`twikit`) + GitHub Actions 实现的免费云端推文监控脚本。定时抓取 `@Saiki_Supadari` 的最新推文，并通过手机 Bark 推送通知（点击通知可直接跳转到对应推文）。

## 功能特点
- **免费云端运行**：利用 GitHub Actions 定时任务（默认每 10 分钟检查一次），无需电脑开机。
- **防重复推送**：通过 `state.json` 记录已推送推文 ID，自动过滤置顶旧推文。
- **Bark 富文本通知**：携带博主头像、区分原创/转发/引用、按分组归档，点击通知直达推文。
- **Cookie 失效提醒**：如果 Cookie 过期或触发风控，会自动发一条 Bark 告警（且不会刷屏）。

---

## 部署步骤（约 5 分钟）

### 1. 获取手机 Bark 推送地址
1. 在 iPhone 上安装并打开 **Bark** App。
2. 复制首页的推送链接，格式类似：`https://api.day.app/你的DeviceKey`（自建 Bark 服务器同样支持）。

### 2. 获取 X (Twitter) 小号的 Cookie（`auth_token` 和 `ct0`）
> **安全建议**：强烈建议使用一个 **X 小号**，并在浏览器无痕模式登录获取 Cookie 后直接关闭无痕窗口（不要点“退出登录”，否则 Cookie 会立刻失效）。

1. 电脑浏览器打开 [x.com](https://x.com) 并登录你的 X 小号。
2. 按 `F12` 打开开发者工具。
3. 切换到 **Application（应用）** -> 左侧 **Cookies** -> 选中 `https://x.com`。
4. 在列表中分别找到以下两项，复制它们的 **Value**：
   - `auth_token`
   - `ct0`

### 3. 上传代码到 GitHub 私有仓库
1. 在 GitHub 上新建一个 **Private（私有）** 仓库（例如 `twitter-bark-monitor`）。
2. 将本目录所有文件推送到该仓库：
   ```bash
   git init
   git add .
   git commit -m "init twitter bark monitor"
   git branch -M main
   git remote add origin https://github.com/<你的用户名>/twitter-bark-monitor.git
   git push -u origin main
   ```

### 4. 配置 GitHub Secrets
进入你的 GitHub 仓库页面 -> **Settings** -> **Secrets and variables** -> **Actions** -> 点击 **New repository secret**，依次添加以下 3 个密钥：

| Secret 名称 | 填写内容 |
| :--- | :--- |
| `BARK_URL` | 你的 Bark 推送地址，如 `https://api.day.app/xxxxxxxx` |
| `X_AUTH_TOKEN` | 第 2 步复制的 `auth_token` |
| `X_CT0` | 第 2 步复制的 `ct0` |

### 5. 手动触发测试
1. 进入仓库的 **Actions** 标签页。
2. 点击左侧的 **Monitor X Tweets to Bark**。
3. 点击右侧的 **Run workflow** -> **Run workflow** 手动运行一次。
4. 约 30 秒后，手机 Bark 应收到一条 **「✅ 已开始监控 @Saiki_Supadari」** 的通知，同时仓库里的 `state.json` 会被自动更新，说明部署成功！

---

## 可选自定义配置
打开 `.github/workflows/monitor.yml` 可以调整：
- **监控频率**：修改 `cron: "*/10 * * * *"`（例如 `*/5 * * * *` 为每 5 分钟，不建议太频繁以免触发 X 风控）。
- **监控多个账号**：修改 `TARGET_USERNAMES`，用英文逗号分隔，例如 `"Saiki_Supadari,another_user"`。
- **是否推送转发（Retweet）**：将 `INCLUDE_RETWEETS` 改为 `"false"` 可只推送原创和引用推文。

## 本地快速测试（可选）
如果你想先在本地 Windows 电脑测试，在项目目录打开 PowerShell：
```powershell
pip install -r requirements.txt
$env:BARK_URL="https://api.day.app/你的Key"
$env:X_AUTH_TOKEN="你的auth_token"
$env:X_CT0="你的ct0"
python monitor.py
```
