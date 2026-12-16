# EC2 部署（AWS EC2 ＋ k3s）

> 正式環境用的設定。沿用 [deploy/k3s](../k3s/) 的所有 manifest，用 kustomize overlay 只改正式環境不同的地方；本機 Lima 的部署（`deploy/k3s/deploy.sh`）不受影響。
>
> 架構與取捨記在 Notion「系統設計 / 雲端架構設計」，完整 SOP 在「系統開發 / 雲端部署」。

## 架構

```
瀏覽器 ── https://<DOMAIN> ──→ EC2（t4g.medium，arm64，ap-southeast-1）
                                └─ k3s：Traefik 80／443（cert-manager 自動申請 Let's Encrypt 憑證）
                                     └─ api × 1、worker × 2、db、redis、migrate
       ── 預簽名網址直接上傳 ──→ AWS S3（取代 MinIO；Pod 用 EC2 的 IAM Role 存取）

Mac ── docker buildx --push ──→ GHCR（private package）──→ k3s 用 ghcr-pull-secret 拉 image
Mac ── ssh ──→ EC2：SSH tunnel 連 k3s API（Mac 的 16443 → EC2 的 6443）
```

## 跟 deploy/k3s 的差別

| 項目 | deploy/k3s（本機 Lima） | deploy/ec2（正式環境） |
|---|---|---|
| 網址 | `http://localhost:8009` | `https://<DOMAIN>`，HTTP 自動轉 HTTPS |
| Traefik 對外埠 | 8009（`traefik-config.yaml`） | 80／443（k3s 預設；**不要**套用 `traefik-config.yaml`） |
| 檔案儲存 | MinIO | AWS S3（`app-config.yaml`） |
| `ENV`、`COOKIE_SECURE` | `.env` 決定 | 固定 `prod`、`true`（`app-config.yaml`） |
| 資料庫帳密 | 寫在 Git 的練習帳密 | 第一次部署時隨機產生 |
| 應用程式金鑰 | `backend/.env` | `backend/.env.prod` |
| image 送進叢集 | `docker save \| limactl shell` 直接匯入 | 推到 GHCR，k3s 用 `ghcr-pull-secret` 拉 |
| api 數量、worker 記憶體上限 | 2 個、1Gi | 1 個、512Mi（t4g.medium 只有 4 GiB，`workloads.yaml`） |

| 檔案 | 內容 |
|---|---|
| [kustomization.yaml](kustomization.yaml) | 引用 `../k3s`，刪掉 MinIO 與 infra-credentials，套用下面的 patch |
| [app-config.yaml](app-config.yaml) | 正式網域、S3、`ENV=prod`、`COOKIE_SECURE=true` |
| [ingress.yaml](ingress.yaml) | 綁網域、TLS、cert-manager 與 HTTP 轉 HTTPS 的 annotation |
| [workloads.yaml](workloads.yaml) | GHCR 的 imagePullSecrets、api 數量、記憶體上限 |
| [redirect-https.yaml](redirect-https.yaml) | Traefik Middleware：HTTP → HTTPS |
| [cluster-issuer.yaml](cluster-issuer.yaml) | Let's Encrypt 簽發者（叢集共用，由 deploy-ec2.sh 另外套用） |
| [settings.env.example](settings.env.example) | 網域、bucket、GHCR image 名稱、SSH 主機等設定的範本 |
| [deploy-ec2.sh](deploy-ec2.sh) | 一鍵部署 |

manifest 裡的 `__DOMAIN__`、`__S3_BUCKET__` 等佔位字由 deploy-ec2.sh 換成 `settings.env` 的值，所以**不要直接 `kubectl apply -k deploy/ec2`**。想看最後會套用什麼：`./deploy/ec2/deploy-ec2.sh --render`。

## 第一次部署

### 1. AWS 準備

1. **S3 bucket**：region 選跟 `S3_REGION` 相同（`ap-southeast-1`），保留「封鎖所有公開存取」。**一定要先建好**：程式只會在 bucket 不存在時嘗試建立，權限不夠會失敗。
2. **bucket 的 CORS**（Permissions → CORS）：

   ```json
   [{ "AllowedOrigins": ["https://<DOMAIN>"], "AllowedMethods": ["PUT", "GET", "HEAD"],
      "AllowedHeaders": ["*"], "MaxAgeSeconds": 3000 }]
   ```

   程式啟動時也會嘗試設定 CORS，但沒有 `s3:PutBucketCORS` 權限時會直接略過，所以手動設一次最保險。
3. **S3 權限**，二選一：
   - **EC2 執行角色（建議）**：建一個 IAM Role 給 EC2，附上下面的政策；`backend/.env.prod` 的 `S3_ACCESS_KEY=`、`S3_SECRET_KEY=` 兩行**保留並留空**，程式會自動用這台機器的角色。整行刪掉的話會用程式預設值 `minioadmin`，S3 會拒絕。另外要把 EC2 的 metadata hop limit 改成 2（見第 4 點）。
   - **IAM 使用者金鑰**：建 IAM 使用者附上同一份政策，把 Access key 填進 `.env.prod`。

   ```json
   { "Version": "2012-10-17", "Statement": [
     { "Effect": "Allow", "Action": ["s3:ListBucket", "s3:GetBucketLocation", "s3:PutBucketCORS", "s3:GetBucketCORS"],
       "Resource": "arn:aws:s3:::<bucket>" },
     { "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
       "Resource": "arn:aws:s3:::<bucket>/*" } ] }
   ```

4. **EC2**：Ubuntu 24.04（64-bit Arm）、t4g.medium（4 GiB；資源設定見 `workloads.yaml`，不夠時升 t4g.large）、gp3 40 GB 加密；Security Group 開 22（只限自己的 IP）、80、443，**不開 6443**；綁一個 Elastic IP。
   **Metadata hop limit 改成 2**：Pod 到 EC2 metadata 服務中間多一層容器網路，hop limit 1（Ubuntu AMI 預設）時 Pod 拿不到 IAM Role 的憑證。
   EC2 → 執行個體 → 動作 → 執行個體設定 → 修改執行個體中繼資料選項 → IMDSv2「必要」、回應跳轉限制（hop limit）填 `2`。或在 Mac 用 AWS CLI：

   ```bash
   aws ec2 modify-instance-metadata-options --region ap-southeast-1 --instance-id <i-xxxx> \
     --http-tokens required --http-put-response-hop-limit 2 --http-endpoint enabled
   ```

   驗證（在 EC2 上跑一個用完即刪的 Pod，應該印出 IAM Role 的 ARN）：

   ```bash
   sudo k3s kubectl run aws-check -n ai-interview --rm -it --restart=Never \
     --image=amazon/aws-cli --env AWS_REGION=ap-southeast-1 -- sts get-caller-identity
   ```
5. **DNS**：`<DOMAIN>` 的 A 記錄指到 Elastic IP（Cloudflare 先設成 DNS only）。`dig +short <DOMAIN>` 回 Elastic IP 才算生效。

### GHCR 拉取憑證

image 放在 GHCR 的 private package，k3s 要用只讀 token 拉。建立方式與 token 權限照 Notion「系統開發 / 雲端部署 / Registry」：

- Mac：`docker login ghcr.io -u WilliamTsai1227`，用有 `write:packages` 的 token（deploy-ec2.sh 用它推 image）。
- EC2：在 `ai-interview` 命名空間建立 `ghcr-pull-secret`（`kubernetes.io/dockerconfigjson`，只有 `read:packages` 的 token）。deploy-ec2.sh 找不到這個 Secret 會直接停下來。
- 第一次推上去後，到 GitHub → Packages 確認 `ai-interview-app` 是 Private。

### 2. 安裝 k3s、Mac 連上叢集

`~/.ssh/config` 加上（Host 名稱要跟 `settings.env` 的 `EC2_SSH` 一樣）：

```
Host ai-ec2
  HostName <Elastic IP>
  User ubuntu
  IdentityFile ~/.ssh/<金鑰>.pem
```

```bash
ssh ai-ec2 'curl -sfL https://get.k3s.io | sh -'
ssh ai-ec2 sudo k3s kubectl get nodes                      # Ready

# kubeconfig 拿回 Mac，server 改成 tunnel 的埠（6443 已經被本機 Lima 用掉）
ssh ai-ec2 sudo cat /etc/rancher/k3s/k3s.yaml \
  | sed 's#https://127.0.0.1:6443#https://127.0.0.1:16443#' > ~/.kube/ec2.yaml
chmod 600 ~/.kube/ec2.yaml
```

deploy-ec2.sh 會自己開關 SSH tunnel。平常想手動下 kubectl 時：

```bash
ssh -fN -L 16443:127.0.0.1:6443 ai-ec2       # 開 tunnel（背景）
export KUBECONFIG=~/.kube/ec2.yaml
kubectl get pods -n ai-interview
```

### 3. 設定檔

```bash
cp deploy/ec2/settings.env.example deploy/ec2/settings.env     # 改網域、bucket、Email
cp backend/.env.example backend/.env.prod                       # 填正式環境的金鑰
```

兩個檔案都已經在 `.gitignore`，不會進 Git。`backend/.env.prod` 至少要改：

| 設定 | 正式環境 |
|---|---|
| `JWT_SECRET` | 重新產生（`openssl rand -hex 32`），不要跟本機共用 |
| `MCP_CONNECTOR_ENC_KEY` | 重新產生（`openssl rand -base64 32`，程式要求 32 bytes 的 base64，用 `-hex` 會啟動失敗），不要跟本機共用；上線後不要換 |
| `OPENAI_API_KEY` | 建議另開一個 OpenAI project 並設用量上限 |
| `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET` | 重新導向 URI 加 `https://<DOMAIN>/api/v1/auth/google/callback` |
| `S3_ACCESS_KEY`、`S3_SECRET_KEY` | 用 EC2 執行角色就**留空**；用 IAM 使用者就填它的金鑰 |
| `ADMIN_*` | 後台帳號，密碼要夠強 |
| `NEWEBPAY_*` | 先用測試商店，審核通過再換正式 |

`.env.prod` 每行只能是 `KEY=值`，註解要放在獨立一行。deploy-ec2.sh 用 `kubectl create secret --from-env-file` 建 Secret，它不會去掉行尾的 `# …`，整串會變成值（例如 `ADMIN_CONSOLE_MINUTES=30   # …` 會讓所有 Pod 啟動失敗）。腳本部署前會檢查，有行尾註解就停下來。
| `LEGAL_OPERATOR_NAME`、`SUPPORT_EMAIL` | 條款與隱私權頁面用，金流審核會看 |

`BASE_URL`、`ENV`、`COOKIE_SECURE`、`S3_ENDPOINT`、`S3_REGION`、`S3_BUCKET`、`REDIS_URL`、`DATABASE_URL` 寫在 `.env.prod` **不會生效**，由 `app-config.yaml` 和 infra-credentials 決定。

### 4. 部署

```bash
./deploy/ec2/deploy-ec2.sh
```

腳本做的事：

1. 讀 `settings.env`，檢查不是範本的值、`.env.prod` 有被 Git 忽略。
2. 開 SSH tunnel，確認連到的叢集節點就是 `EC2_SSH` 這台（避免部署到本機 Lima）。
3. backend／frontend 有沒 commit 的改動就停下來；確認有 `ghcr-pull-secret`；依節點的 CPU 架構 build image，用 commit 當 tag 推到 GHCR（GHCR 已有同一個 tag 就略過），印出 digest。
4. 第一次部署時用隨機密碼建立 infra-credentials；`.env.prod` 有改才更新 app-secrets 並重啟 Pod。
5. 沒有 cert-manager 就安裝，再套用 Let's Encrypt 的 ClusterIssuer。
6. 重建 migrate Job、套用全部設定，等 migration 與滾動更新完成，最後印出憑證狀態。

### 5. 換成正式憑證

`ACME_ENV=staging` 時瀏覽器會顯示不安全，這是正常的，用來確認整條流程通了，又不會因為失敗太多次被 Let's Encrypt 限速。確認 `kubectl get certificate -n ai-interview` 是 `READY True` 之後：

```bash
# settings.env 改 ACME_ENV=prod
kubectl delete secret ai-interview-tls -n ai-interview    # 刪掉 staging 憑證，cert-manager 會重新申請
./deploy/ec2/deploy-ec2.sh
```

### 6. 驗證

```bash
curl -I http://<DOMAIN>                       # 301 轉到 https
curl -i https://<DOMAIN>/api/v1/health        # 200
```

再用瀏覽器：註冊／Google 登入、上傳履歷（開發者工具看 PUT 到 S3 是 200）、跑一場面試到報告、藍新測試卡付款。最後跑一次不停機演練：

```bash
backend/.venv/bin/python backend/tests/rollout_drill.py --deploy ./deploy/ec2/deploy-ec2.sh --out drill.json
```

## 日常

| 目的 | 指令 |
|---|---|
| 部署新版本 | `./deploy/ec2/deploy-ec2.sh` |
| 看 log | `kubectl logs -n ai-interview deploy/api -f`、`kubectl logs -n ai-interview -l app=worker -f` |
| 回到上一版 | `kubectl rollout undo deployment/api -n ai-interview` |
| 進資料庫 | `kubectl exec -it -n ai-interview db-0 -- psql -U ai ai_interview` |
| AI 成本與毛利報表 | `kubectl exec -i -n ai-interview db-0 -- psql -U ai ai_interview < deploy/ec2/ai-cost.sql`（只讀；期間改檔案開頭的 `days`） |
| 憑證狀態 | `kubectl get certificate -n ai-interview`、卡住時 `kubectl describe certificate -n ai-interview` |

## 備份

- **資料庫密碼**存在 Secret `infra-credentials`，另外存一份到密碼管理工具：
  `kubectl get secret infra-credentials -n ai-interview -o jsonpath='{.data.POSTGRES_PASSWORD}' | base64 -d`
- **EBS 快照**：EC2 → Lifecycle Manager，每天 1 次、保留 7 份。
- **pg_dump 到 S3**：尚未實作（之後加 CronJob）。

## 已知限制

- **單節點**：資料庫、Redis 只有 1 份，在 EC2 的 EBS 上；機器壞掉要靠快照還原。
- **還沒有 CI/CD**：目前從 Mac 手動 build、推 GHCR。之後改成 GitHub Actions 用 `GITHUB_TOKEN` 推。EC2 上的舊 image 由 k3s 在硬碟快滿時自動清除。
- **記憶體**：t4g.medium 的資源上限是估的，部署後用 `kubectl top pods -n ai-interview` 量測再調 `workloads.yaml`。
- **Notion 連接器**：回呼網址由 `BASE_URL` 組出來；Notion 端是否需要另外登記，上線後實測一次。
