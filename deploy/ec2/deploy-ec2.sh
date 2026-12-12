#!/usr/bin/env bash
# 部署到 AWS EC2 上的 k3s：build image 推到 GHCR → 建金鑰 → 裝 cert-manager → 套用設定 → 等 migration 和滾動更新完成
#   用法（在專案根目錄）：
#     ./deploy/ec2/deploy-ec2.sh            部署
#     ./deploy/ec2/deploy-ec2.sh --render   只印出換好值的 manifest，不連 EC2、不改任何東西
#   需要：deploy/ec2/settings.env（從 settings.env.example 複製）、backend/.env.prod、
#         Mac 上 docker login ghcr.io（push 權限）、EC2 的 ai-interview 命名空間裡有 ghcr-pull-secret。完整步驟見 deploy/ec2/README.md
# 本機 Lima 的部署（deploy/k3s/deploy.sh）不受影響。
set -euo pipefail
cd "$(dirname "$0")/../.."

NS=ai-interview
DIR=deploy/ec2
SETTINGS=$DIR/settings.env
ENV_FILE=backend/.env.prod
RENDER_ONLY=false
[[ ${1:-} == "--render" ]] && RENDER_ONLY=true

die() { echo "錯誤：$*" >&2; exit 1; }

# ---------- 讀設定 ----------
[[ -f $SETTINGS ]] || die "找不到 ${SETTINGS}，先複製 $DIR/settings.env.example 再修改"
set -a; source "$SETTINGS"; set +a
for v in DOMAIN ACME_EMAIL ACME_ENV S3_REGION S3_BUCKET IMAGE_REPO EC2_SSH KUBECONFIG_EC2 TUNNEL_PORT; do
  [[ -n ${!v:-} ]] || die "$SETTINGS 沒有設定 $v"
done
[[ $DOMAIN == *example.com || $ACME_EMAIL == *example.com || $S3_BUCKET == *change-me* ]] \
  && die "$SETTINGS 還是範本的值（example.com／change-me），請改成自己的"
case $ACME_ENV in
  staging) ACME_SERVER=https://acme-staging-v02.api.letsencrypt.org/directory ;;
  prod)    ACME_SERVER=https://acme-v02.api.letsencrypt.org/directory ;;
  *) die "ACME_ENV 只能是 staging 或 prod" ;;
esac
CERT_MANAGER_URL=${CERT_MANAGER_URL:-https://github.com/cert-manager/cert-manager/releases/latest/download/cert-manager.yaml}

# 把 manifest 裡的 __DOMAIN__ 這類佔位字換成 settings.env 的值；有漏掉的佔位字就停下來
fill() {
  sed -e "s|__DOMAIN__|$DOMAIN|g" -e "s|__S3_REGION__|$S3_REGION|g" -e "s|__S3_BUCKET__|$S3_BUCKET|g" \
      -e "s|__ACME_EMAIL__|$ACME_EMAIL|g" -e "s|__ACME_SERVER__|$ACME_SERVER|g" -e "s|__ACME_ENV__|$ACME_ENV|g" -e "s|image: ai-interview-app:dev|image: $IMAGE|"
}
[[ $IMAGE_REPO == ghcr.io/* && $IMAGE_REPO == "$(tr "[:upper:]" "[:lower:]" <<<"$IMAGE_REPO")" ]] || die "IMAGE_REPO 要是 ghcr.io/ 開頭、全部小寫：$IMAGE_REPO"
# tag 用 git commit：GHCR 上同一個 tag 不覆寫，看 tag 就知道部署的是哪個版本，回滾也找得到
TAG=$(git rev-parse --short=12 HEAD)
IMAGE=$IMAGE_REPO:$TAG

MANIFEST=$(kubectl kustomize $DIR | fill)
ISSUER=$(fill < $DIR/cluster-issuer.yaml)
if grep -qE '__[A-Z0-9_]+__' <<<"$MANIFEST$ISSUER"; then
  die "還有沒換掉的佔位字：$(grep -oE '__[A-Z0-9_]+__' <<<"$MANIFEST$ISSUER" | sort -u | tr '\n' ' ')"
fi
if $RENDER_ONLY; then
  printf '%s\n---\n%s\n' "$MANIFEST" "$ISSUER"
  exit 0
fi

# ---------- 檢查要部署的東西 ----------
# 正式環境只部署已經 commit 的版本：有沒 commit 的改動時，image 內容跟 tag 對不上
[[ -z $(git status --porcelain -- backend frontend) ]] \
  || die "backend／frontend 有還沒 commit 的改動，先 commit 再部署（image 的 tag 是 commit，內容要跟它一致）"
[[ -f $ENV_FILE ]] || die "找不到 ${ENV_FILE}（正式環境的金鑰），見 $DIR/README.md"
git check-ignore -q "$ENV_FILE" || die "$ENV_FILE 沒有被 .gitignore 排除，先加進 .gitignore 避免金鑰進 Git"
# kubectl --from-env-file 不會去掉行尾的「# …」，整串會變成值、Pod 啟動就失敗；只印行號和變數名稱，不印值
inline=$(grep -nE '^[A-Za-z_][A-Za-z0-9_]*=.*[[:space:]]#' "$ENV_FILE" | cut -d= -f1 || true)
[[ -z $inline ]] || die "$ENV_FILE 有行尾註解，註解要放在獨立一行：$(tr '\n' ' ' <<<"$inline")"
git check-ignore -q "$SETTINGS" || die "$SETTINGS 沒有被 .gitignore 排除"

# ---------- 連上 EC2 的 k3s（SSH tunnel） ----------
export KUBECONFIG=${KUBECONFIG_EC2/#\~/$HOME}
[[ -f $KUBECONFIG ]] || die "找不到 ${KUBECONFIG}，見 $DIR/README.md〈Mac 連上叢集〉"
server=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')
[[ $server == "https://127.0.0.1:$TUNNEL_PORT" ]] \
  || die "$KUBECONFIG 的 server 是 ${server}，應該是 https://127.0.0.1:${TUNNEL_PORT}（經 SSH tunnel 連 EC2）"

SOCK=$(mktemp -u "${TMPDIR:-/tmp}/ai-ec2-tunnel.XXXXXX")
if ! kubectl --request-timeout=5s get --raw=/readyz >/dev/null 2>&1; then
  echo "==> 開 SSH tunnel：127.0.0.1:$TUNNEL_PORT → $EC2_SSH:6443"
  ssh -fNM -S "$SOCK" -o ExitOnForwardFailure=yes -L "$TUNNEL_PORT:127.0.0.1:6443" "$EC2_SSH"
  trap 'ssh -S "$SOCK" -O exit "$EC2_SSH" >/dev/null 2>&1 || true' EXIT
  kubectl --request-timeout=10s get --raw=/readyz >/dev/null || die "tunnel 開了但連不上 k3s"
fi

# 確認連到的叢集就是 EC2 這台，避免部署到別的叢集
node=$(kubectl get nodes -o jsonpath='{.items[0].metadata.name}')
host=$(ssh "$EC2_SSH" hostname)
[[ $node == "$host" ]] || die "叢集的節點是 ${node}，但 $EC2_SSH 的主機名稱是 ${host}，不是同一台"
ARCH=$(kubectl get nodes -o jsonpath='{.items[0].status.nodeInfo.architecture}')
echo "==> 部署到 ${EC2_SSH}（節點 ${node}，${ARCH}），網址 https://$DOMAIN"

# Traefik 被改成 8009 時正式環境開不了 80／443（deploy/k3s/traefik-config.yaml 只給本機 Lima 用）
if kubectl get helmchartconfig traefik -n kube-system -o jsonpath='{.spec.valuesContent}' 2>/dev/null | grep -q 8009; then
  die "這個叢集套用過 deploy/k3s/traefik-config.yaml（對外埠 8009）。執行 kubectl delete -f deploy/k3s/traefik-config.yaml 後再部署"
fi

# ---------- image：build 後推到 GHCR，k3s 用 ghcr-pull-secret 拉 ----------
kubectl get secret ghcr-pull-secret -n $NS >/dev/null 2>&1 \
  || die "$NS 命名空間裡沒有 ghcr-pull-secret，k3s 拉不到 GHCR 的 private image。建立方式見 $DIR/README.md〈GHCR 拉取憑證〉"
if docker buildx imagetools inspect "$IMAGE" >/dev/null 2>&1; then
  echo "==> GHCR 已經有 ${IMAGE}，略過 build"
else
  echo "==> build 並推到 GHCR：${IMAGE}（linux/${ARCH}）"
  # source 標籤讓 GHCR 把 package 關聯到這個 repo（Package 頁面會顯示 repo，之後 GitHub Actions 也比較好授權）
  docker buildx build --platform "linux/$ARCH" -f backend/Dockerfile -t "$IMAGE" \
    --label org.opencontainers.image.source=https://github.com/WilliamTsai1227/AI_Interview \
    --label org.opencontainers.image.revision="$(git rev-parse HEAD)" \
    --push . \
    || die "build 或推送失敗。推送被拒絕時先 docker login ghcr.io（要有 write:packages 的 token）"
fi
echo "==> image digest：$(docker buildx imagetools inspect "$IMAGE" --format '{{json .Manifest.Digest}}' 2>/dev/null || echo 查不到)"

# ---------- 命名空間與金鑰 ----------
kubectl apply -f deploy/k3s/namespace.yaml

if ! kubectl get secret infra-credentials -n $NS >/dev/null 2>&1; then
  # 只在第一次建立：資料庫初始化後密碼就寫進磁碟了，之後換密碼要進 psql 用 ALTER USER
  pw=$(openssl rand -hex 24)
  kubectl create secret generic infra-credentials -n $NS \
    --from-literal=POSTGRES_USER=ai --from-literal=POSTGRES_PASSWORD="$pw" --from-literal=POSTGRES_DB=ai_interview \
    --from-literal=DATABASE_URL="postgresql://ai:$pw@db:5432/ai_interview"
  echo "==> 已用隨機密碼建立 infra-credentials（備份方式見 $DIR/README.md）"
fi

secret_changed=false
# backend/.env.prod 的金鑰放進 Secret，記下檔案的雜湊值：之後有改才重啟 Pod（Pod 只在啟動時讀環境變數）
sha=$(shasum -a 256 "$ENV_FILE" | cut -c1-16)
old=$(kubectl get secret app-secrets -n $NS -o jsonpath='{.metadata.annotations.env-sha}' 2>/dev/null || true)
if [[ $sha != "$old" ]]; then
  kubectl create secret generic app-secrets -n $NS --from-env-file="$ENV_FILE" --dry-run=client -o yaml \
    | kubectl annotate -f - --local env-sha="$sha" -o yaml | kubectl apply -f -
  [[ -n $old ]] && secret_changed=true
fi

# ---------- HTTPS：cert-manager ----------
if ! kubectl get namespace cert-manager >/dev/null 2>&1; then
  echo "==> 安裝 cert-manager（${CERT_MANAGER_URL}）"
  kubectl apply -f "$CERT_MANAGER_URL"
fi
kubectl wait --for=condition=Available deployment --all -n cert-manager --timeout=300s
# webhook 剛就緒時偶爾還不收請求，重試幾次
for i in 1 2 3 4 5 6; do
  if kubectl apply -f - <<<"$ISSUER"; then break; fi
  [[ $i == 6 ]] && die "ClusterIssuer 套用失敗"
  echo "    cert-manager webhook 還沒好，10 秒後重試"; sleep 10
done

# ---------- 套用與等待 ----------
echo "==> 套用設定"
kubectl delete job migrate -n $NS --ignore-not-found   # Job 建立後不能修改，刪掉重建才會用新 image 再跑一次
kubectl apply -f - <<<"$MANIFEST"

echo "==> 等 migration 完成"
kubectl wait --for=condition=complete job/migrate -n $NS --timeout=300s

if $secret_changed; then
  kubectl rollout restart deployment/api deployment/worker-interactive deployment/worker-default -n $NS
fi

echo "==> 等滾動更新完成"
for d in api worker-interactive worker-default; do
  kubectl rollout status deployment/$d -n $NS --timeout=300s
done

echo "==> HTTPS 憑證（READY 是 True 才代表簽好了；第一次通常要 1～2 分鐘）"
kubectl get certificate -n $NS || true
[[ $ACME_ENV == staging ]] && echo "    目前是 Let's Encrypt staging 憑證，瀏覽器會顯示不安全。試通後把 ACME_ENV 改成 prod，見 README"
echo "==> 完成：https://$DOMAIN"
