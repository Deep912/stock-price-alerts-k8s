# Stock price alerts

You pick a stock, set a target price, and the app tells you when the price crosses it. It uses real NSE prices from Yahoo Finance.

I had just finished a Kubernetes course and wanted to run something of my own instead of the course app, so I made this.

## What's inside

- **price-feed** gets the prices every minute and checks the alerts
- **web** is the page where you add and see alerts
- **redis** holds the latest prices
- **postgres** stores the alerts

I wrote the Dockerfiles, the Compose file and all the Kubernetes YAML. I used AI for the Python code, because my focus here was the DevOps side.

## Running it

Make a `.env` file first with any password you like:

```
POSTGRES_PASSWORD=yourpassword
```

With Docker:

```
docker compose up --build
```

Then open http://localhost:8000

With minikube:

```
minikube start
minikube image build -t price-feed:v1 ./price-feed
minikube image build -t stock-web:v1 ./web
kubectl create secret generic postgres-secret --from-env-file=.env
kubectl apply -f k8s/
minikube service web
```

## The bug that got me

Everything worked in Docker Compose. Then I moved it to Kubernetes and the web pod went into CrashLoopBackOff. The other 3 pods were fine.

I ran `kubectl describe pod` first, but it didn't tell me much. The container was starting and then dying after a second. So I checked the logs and found this:

```
ValueError: invalid literal for int() with base 10: 'tcp://10.101.174.234:6379'
```

My app reads `REDIS_PORT` and expects just `6379`. But that IP was my redis Service. It turns out Kubernetes adds its own variables to pods for every Service, and because I named mine `redis`, it made one called `REDIS_PORT` too. Same name, different value, so the app crashed.

The fix was two lines in `web-deployment.yaml`:

```yaml
- name: REDIS_PORT
  value: "6379"
```

price-feed never had this problem because I had already set it there.

Lesson for me: if the container starts and then crashes, go straight to the logs.

## Does the data survive?

I added an alert, deleted the postgres pod and waited for the new one to come up. The alert was still there, because the data is on a PVC and not inside the pod.

## What's next

- health probes for web
- GitHub Actions to build the images on every push
