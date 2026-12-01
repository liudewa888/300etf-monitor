## 后续更新
```bash
# 本地打包
npm run pack

# 上传到服务器
# scp -r dist/ etf-web.tar.gz root@172.16.17.32:/root/home/node/app/etf/next


# 服务器
cd /root/home/node/app/etf

rm -rf next/

mkdir next

tar xzf etf-web.tar.gz  -C next

docker restart node
```
## 测试命令
```bash
curl -s -D- -o /dev/null http://127.0.0.1:8008/api/data | grep -i x-data-source
```
