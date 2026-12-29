
# Zookeeper Operator

### Project status: beta

The project is currently beta. While no breaking API changes are currently planned, we reserve the right to address bugs and change the API before the project is declared stable.

## Table of Contents

- [Zookeeper Operator](#zookeeper-operator)
    - [Project status: beta](#project-status-beta)
  - [Table of Contents](#table-of-contents)
    - [Overview](#overview)
  - [Requirements](#requirements)
  - [Usage](#usage)
    - [Install the operator](#install-the-operator)
      - [Install via helm](#install-via-helm)
      - [Manual deployment](#manual-deployment)
    - [Deploy a sample Zookeeper cluster](#deploy-a-sample-zookeeper-cluster)
      - [Manual deployment](#manual-deployment-1)
    - [Configure ZooKeeper logging](#configure-zookeeper-logging)
    - [Deploy a sample Zookeeper cluster with Ephemeral storage](#deploy-a-sample-zookeeper-cluster-with-ephemeral-storage)
    - [Deploy a sample Zookeeper cluster with Istio](#deploy-a-sample-zookeeper-cluster-with-istio)
    - [Upgrade a Zookeeper cluster](#upgrade-a-zookeeper-cluster)
      - [Trigger the upgrade manually](#trigger-the-upgrade-manually)
    - [Upgrade the Operator](#upgrade-the-operator)
    - [Uninstall the Zookeeper cluster](#uninstall-the-zookeeper-cluster)
      - [Manual uninstall](#manual-uninstall)
    - [Uninstall the operator](#uninstall-the-operator)
      - [Uninstall via helm](#uninstall-via-helm-1)
      - [Manual uninstall](#manual-uninstall-1)
    - [The AdminServer](#the-adminserver)
  - [Development](#development)
    - [API-server integration tests](#api-server-integration-tests)
    - [Update dependencies](#update-dependencies)
    - [Build the operator image](#build-the-operator-image)
    - [Published Docker Images](#published-docker-images)
    - [Direct access to the cluster](#direct-access-to-the-cluster)
    - [Run the operator locally](#run-the-operator-locally)
    - [Installation on Google Kubernetes Engine](#installation-on-google-kubernetes-engine)
    - [How to build Zookeeper Operator](#how-to-build-zookeeper-operator)


### Overview

This operator manages Apache ZooKeeper clusters and uses Zookeeper dynamic reconfiguration to handle node membership.

The operator itself is built with the [Operator framework](https://github.com/operator-framework/operator-sdk).

## Requirements

- Access to a Kubernetes **1.34 or newer** cluster.
- Helm **3.8 or newer** for stable OCI chart installation (CI also checks Helm 4).

Live CI targets the oldest Kubernetes minor that [upstream still supports](https://kubernetes.io/releases/),
including releases in security-only maintenance. See `.github/workflows/e2e.yaml`
for the exact kind node image. Use current security patches in production; the CI
pins are reproducible test fixtures.
Kubernetes versions below 1.34 are no longer supported, and the Helm chart
rejects them. Keep an earlier operator/chart release for older clusters.

## Usage

We recommend using our [helm charts](charts) for all installation and upgrades. The helm chart for zookeeper operator is published to GitHub Container Registry (GHCR).

### Install the operator

> Note: if you are running on Google Kubernetes Engine (GKE), please [check this first](#installation-on-google-kubernetes-engine).

#### Install via helm

To install the zookeeper operator using helm:

> **Note:** You can view all available versions at [https://github.com/adobe/zookeeper-operator/pkgs/container/zookeeper-operator%2Fzookeeper-operator](https://github.com/adobe/zookeeper-operator/pkgs/container/zookeeper-operator%2Fzookeeper-operator)


```bash
# Install the CRDs
kubectl create -f https://raw.githubusercontent.com/adobe/zookeeper-operator/master/config/crd/bases/zookeeper.pravega.io_zookeeperclusters.yaml


# Install latest version
helm install zookeeper-operator oci://ghcr.io/adobe/helm-charts/zookeeper-operator --set crd.create=false

# Or install a specific version
helm install zookeeper-operator oci://ghcr.io/adobe/helm-charts/zookeeper-operator --version [VERSION] --set crd.create=false
```

For more detailed configuration options, refer to [this](charts/zookeeper-operator#installing-the-chart).

These commands manage the CRD outside Helm. Apply the CRD manifest matching the
operator release before upgrading. For chart-managed CRDs and existing-release
transitions, follow the [CRD ownership contract](charts/zookeeper-operator#crd-ownership-and-upgrades).

#### Manual deployment

Register the `ZookeeperCluster` custom resource definition (CRD).

```
$ kubectl create -f config/crd/bases
```

You can choose to enable Zookeeper operator for all namespaces or just for a specific namespace. The example is using the `default` namespace, but feel free to edit the Yaml files and use a different namespace.

The Kustomize bundle (`config/default`) grants its dedicated
`zookeeper-operator` service account cluster-wide permissions through the generated
role. Its deployment watches only its own namespace by default. For namespace-only
authorization, use `default_ns_rbac.yaml` below instead of the Kustomize bundle.
When changing namespaces in manual manifests, update service-account subjects in
the bindings as well. Never bind operator roles to the namespace's `default`
service account.

Create the operator role and role binding.

```
// default namespace
$ kubectl create -f config/rbac/default_ns_rbac.yaml

// all namespaces
$ kubectl create -f config/rbac/all_ns_rbac.yaml
```

Deploy the Zookeeper operator.

The checked-in default Kustomize bundle uses the published operator release,
not a test repository. For a custom build, `make deploy IMG=<image-reference>`
sets the image override (as before, this updates the local manager
Kustomization). `TEST_IMAGE` is reserved for explicit test targets;
`make test-e2e-remote` passes its built image to `deploy` through `IMG`.
The `config/e2e` overlay instead selects `zookeeper-operator:e2e` with
`IfNotPresent` for direct loading into kind; it does not change production pull
policies or require a registry.

```
$ kubectl create -f config/manager/manager.yaml
```

Verify that the Zookeeper operator is running.

```
$ kubectl get deploy
NAME                 DESIRED   CURRENT   UP-TO-DATE   AVAILABLE   AGE
zookeeper-operator   1         1         1            1           12m
```

The operator serves `/healthz` (process liveness) and `/readyz` on
`--health-probe-bind-address` (default `:8081`), separately from metrics.
Helm and Kustomize deployments probe this container port without exposing a
Service. Readiness requires manager cache initialization and becomes false on
shutdown; standby managers can be ready without holding the leader lease.
Neither probe reports ZooKeeper ensemble readiness or requires ZooKeeper to be
available. Use each `ZookeeperCluster`'s status to check its ensemble.

### Deploy a sample Zookeeper cluster

#### Manual deployment

Create a Yaml file called `zk.yaml` with the following content to install a 3-node Zookeeper cluster.

```yaml
apiVersion: "zookeeper.pravega.io/v1beta1"
kind: "ZookeeperCluster"
metadata:
  name: "zookeeper"
spec:
  replicas: 3
```

```
$ kubectl create -f zk.yaml
```

After a couple of minutes, all cluster members should become ready.

```
$ kubectl get zk

NAME        REPLICAS   READY REPLICAS    VERSION   DESIRED VERSION   INTERNAL ENDPOINT    EXTERNAL ENDPOINT   AGE
zookeeper   3          3                 0.2.8     0.2.8             10.100.200.18:2181   N/A                 94s
```
>Note: when the Version field is set as well as Ready Replicas are equal to Replicas that signifies our cluster is in Ready state

Additionally, check the output of describe command which should show the following cluster condition

```
$ kubectl describe zk

Conditions:
  Last Transition Time:    2020-05-18T10:17:03Z
  Last Update Time:        2020-05-18T10:17:03Z
  Status:                  True
  Type:                    PodsReady

```
>Note: User should wait for the Pods Ready condition to be True

```
$ kubectl get all -l app=zookeeper
NAME                     DESIRED   CURRENT   AGE
statefulsets/zookeeper   3         3         2m

NAME             READY     STATUS    RESTARTS   AGE
po/zookeeper-0   1/1       Running   0          2m
po/zookeeper-1   1/1       Running   0          1m
po/zookeeper-2   1/1       Running   0          1m

NAME                     TYPE        CLUSTER-IP      EXTERNAL-IP   PORT(S)             AGE
svc/zookeeper-client     ClusterIP   10.31.243.173   <none>        2181/TCP            2m
svc/zookeeper-headless   ClusterIP   None            <none>        2888/TCP,3888/TCP   2m
```

```
apiVersion: "zookeeper.pravega.io/v1beta1"
kind: "ZookeeperCluster"
metadata:
  name: "example"
spec:
  pod:
    serviceAccountName: "zookeeper"
    resources:
        requests:
          cpu: 200m
          memory: 256Mi
        limits:
          cpu: 200m
          memory: 256Mi
```

### ZooKeeper startup probe

The operator adds a startup probe to the ZooKeeper container. The liveness and
readiness probes start only after ZooKeeper answers. By default ZooKeeper has 300
seconds to start. If it needs more, for example to load a large database, raise
`spec.probes.livenessProbe.initialDelaySeconds`: the startup probe allows
`initialDelaySeconds + periodSeconds * failureThreshold` of the liveness probe
when that is longer than 300 seconds. A higher delay also delays the first
liveness check.

### Configure ZooKeeper logging

Configure ZooKeeper server logging through `spec.logging`. Omitted settings preserve
the existing INFO threshold and text format.

| Field | Values | Default |
|---|---|---|
| `spec.logging.level` | `ALL`, `TRACE`, `DEBUG`, `INFO`, `WARN`, `ERROR`, `OFF` | `INFO` |
| `spec.logging.format` | `text`, `json` | `text` |

Values are case-sensitive. The level applies to the root logger, the console
threshold, and the `org.apache.zookeeper` and `org.eclipse.jetty` loggers. For
example, WARN suppresses INFO messages from `ruok` health probes:

```yaml
spec:
  logging:
    level: WARN
    format: text
```

For JSON Lines output, use:

```yaml
spec:
  logging:
    level: INFO
    format: json
```

The default image is
`ghcr.io/adobe/zookeeper-operator/zookeeper:3.9.7-0.2.15-adobe-20261228`.
It contains ZooKeeper 3.9.7 and Logback 1.3.15 with the built-in JSON encoder.
Existing clusters keep their explicitly stored image tags. An older default,
`3.8.4-0.2.15-adobe-20250923`, cannot apply logging changes; upgrade it before
changing `spec.logging`. The operator rejects customized logging for that image
without rolling its pods. Other older or custom images must support copying the
operator-generated Logback files; JSON also requires
`ch.qos.logback.classic.encoder.JsonEncoder` and is not guaranteed for ZooKeeper
3.8 images.
Startup scripts, helper processes and JVM diagnostics can still emit plain text.

Changing effective logging settings automatically triggers a StatefulSet rolling
update. The operator updates the ConfigMap first and manages the
`zookeeper.pravega.io/logback-hash` and `zookeeper.pravega.io/logback-config`
pod-template annotations; do not set these keys manually. For new clusters and
existing clusters after a logging change, the Logback file is projected from
each pod's template, so delayed ConfigMap updates cannot make a restarted pod
use another logging revision. During the first logging rollout on an existing
unprojected cluster, an old pod that restarts before replacement can pick up
the new ConfigMap contents early. There is no separate
`triggerRollingRestart` step. Reapplying unchanged settings does not cause another
rollout. The hash annotation is absent for INFO/text
defaults, so enabling this feature does not restart unchanged default clusters.
Returning customized logging to INFO/text removes the annotation and rolls pods
back to default logging.

**Rolling updates can reconnect clients and cause leader elections. A single-node
cluster has downtime during its restart.** Logging is not live-reloaded: the
existing writable `/data/conf/logback.xml` copy and startup behavior are preserved.
The quiet Logback configuration, legacy Log4j configurations and custom JVM
arguments are unchanged. Explicit JVM overrides selecting another Logback file
continue to take precedence over the generated configuration.

Upgrade the CRD before using these fields, including Helm installations that
manage CRDs separately from the chart:

```bash
kubectl apply --server-side -f config/crd/bases/zookeeper.pravega.io_zookeeperclusters.yaml
```

### Deploy a sample Zookeeper cluster with Ephemeral storage

Create a Yaml file called `zk.yaml` with the following content to install a 3-node Zookeeper cluster.

```yaml
apiVersion: "zookeeper.pravega.io/v1beta1"
kind: "ZookeeperCluster"
metadata:
  name: "example"
spec:
  replicas: 3        
  storageType: ephemeral
```

```
$ kubectl create -f zk.yaml
```

After a couple of minutes, all cluster members should become ready.

```
$ kubectl get zk

NAME      REPLICAS   READY REPLICAS   VERSION   DESIRED VERSION   INTERNAL ENDPOINT    EXTERNAL ENDPOINT   AGE
example   3          3                 0.2.7     0.2.7             10.100.200.18:2181   N/A                 94s
```
#### Storage admission and compatibility

`spec.storageType` accepts `ephemeral` or `persistence`, case-insensitively.
An omitted or empty value selects persistence, even if an `ephemeral` block
is present. New objects must set `storageType: ephemeral` to use ephemeral
storage. Only the matching `ephemeral` or `persistence` configuration block
may be supplied; both blocks are optional. Misspelled modes and contradictory
blocks are rejected by the CRD.

When a `persistence` block is present, admission defaults its omitted
`reclaimPolicy` to `Retain`; explicit `Delete` and `Retain` are preserved.
Admission does not create storage blocks or default PVC specifications.
The controller retains its fallback defaults, including persistent storage
when the mode is omitted, `ReadWriteOnce` access and a `20Gi` storage request
when none is specified.

On Kubernetes 1.34, the schema uses an explicit update-aware CEL rule.
Existing invalid storage configurations can still receive unrelated
metadata, status and spec updates while all three storage fields remain
unchanged. Changing any of `storageType`, `persistence` or `ephemeral`
requires the resulting combination to be valid. This is admission validation,
not a storage migration: changing the mode does not move existing data.
Back up data and plan any actual storage change separately.

Apply the release's CRD before upgrading the operator. Reapplying the previous
CRD restores its admission behavior without deleting custom resources or
PVCs; do not delete/recreate the CRD for rollback. Existing stored defaults
remain. No PVC retention or ownership behavior changes in this update.

>Note: In case of ephemeral storage, the cluster may not be able to come back up if more than quorum number of nodes are restarted simultaneously.

>Note: In case of ephemeral storage, there will be loss of data when the node gets restarted.

### Deploy a sample Zookeeper cluster with Istio
Create a Yaml file called `zk-with-istio.yaml` with the following content to install a 3-node Zookeeper cluster.

```yaml
apiVersion: zookeeper.pravega.io/v1beta1
kind: ZookeeperCluster
metadata:
  name: zk-with-istio
spec:
  replicas: 3
  config:
    initLimit: 10
    tickTime: 2000
    syncLimit: 5
    quorumListenOnAllIPs: true
```

```
$ kubectl create -f zk-with-istio.yaml
```

### Upgrade a Zookeeper cluster

#### Trigger the upgrade manually

To initiate an upgrade process manually, a user has to update the `spec.image.tag` field of the `ZookeeperCluster` custom resource. This can be done in three different ways using the `kubectl` command.
1. `kubectl edit zk <name>`, modify the `tag` value in the YAML resource, save, and exit.
2. If you have the custom resource defined in a local YAML file, e.g. `zk.yaml`, you can modify the `tag` value, and reapply the resource with `kubectl apply -f zk.yaml`.
3. `kubectl patch zk <name> --type='json' -p='[{"op": "replace", "path": "/spec/image/tag", "value": "X.Y.Z"}]'`.

After the `tag` field is updated, the StatefulSet will detect the version change and it will trigger the upgrade process.

To detect whether a `ZookeeperCluster` upgrade is in progress or not, check the output of the command `kubectl describe zk`. Output of this command should contain the following entries

```
$ kubectl describe zk

status:
Last Transition Time:    2020-05-18T10:25:12Z
Last Update Time:        2020-05-18T10:25:12Z
Message:                 0
Reason:                  Updating Zookeeper
Status:                  True
Type:                    Upgrading
```
Additionally, the Desired Version will be set to the version that we are upgrading our cluster to.

```
$ kubectl get zk

NAME            REPLICAS   READY REPLICAS   VERSION   DESIRED VERSION   INTERNAL ENDPOINT     EXTERNAL ENDPOINT   AGE
zookeeper       3          3                0.2.6     0.2.7             10.100.200.126:2181   N/A                 11m

```
Once the upgrade completes, the Version field is set to the Desired Version, as shown below

```
$ kubectl get zk

NAME            REPLICAS   READY REPLICAS   VERSION   DESIRED VERSION   INTERNAL ENDPOINT     EXTERNAL ENDPOINT   AGE
zookeeper       3          3                0.2.7     0.2.7             10.100.200.126:2181   N/A                 11m


```
Additionally, the Upgrading status is set to False and PodsReady status is set to True, which signifies that the upgrade has completed, as shown below

```
$ kubectl describe zk

Status:
  Conditions:
    Last Transition Time:    2020-05-18T10:28:22Z
    Last Update Time:        2020-05-18T10:28:22Z
    Status:                  True
    Type:                    PodsReady
    Last Transition Time:    2020-05-18T10:28:22Z
    Last Update Time:        2020-05-18T10:28:22Z
    Status:                  False
    Type:                    Upgrading
```
>Note: The value of the tag field should not be modified while an upgrade is already in progress.

### Upgrade the Operator

For upgrading the zookeeper operator check the document [operator-upgrade](doc/operator-upgrade.md)

### Uninstall the Zookeeper cluster


#### Manual uninstall

```
$ kubectl delete -f zk.yaml
```

### Uninstall the operator

> Note that the Zookeeper clusters managed by the Zookeeper operator will NOT be deleted even if the operator is uninstalled.

#### Uninstall via helm

Refer to [this](charts/zookeeper-operator#uninstalling-the-chart).

#### Manual uninstall

To delete all clusters, delete all cluster CR objects before uninstalling the operator.

```
$ kubectl delete -f config/manager/manager.yaml
$ kubectl delete -f config/rbac/default_ns_rbac.yaml
// or, depending on how you deployed it
$ kubectl delete -f config/rbac/all_ns_rbac.yaml
```

### The AdminServer
The AdminServer is an embedded Jetty server that provides an HTTP interface to the four letter word commands. This port is made accessible to the outside world via the AdminServer service.
By default, the server is started on port 8080, but this configuration can be modified by providing the desired port number within the values.yaml file of the zookeeper cluster charts
```
ports:
   - containerPort: 8118
     name: admin-server
```
This would bring up the AdminServer service on port 8118 as shown below
```
$ kubectl get svc
NAME                                TYPE           CLUSTER-IP       EXTERNAL-IP    PORT(S)
zookeeper-admin-server              LoadBalancer   10.100.200.104   10.243.39.62   8118:30477/TCP
```
The commands are issued by going to the URL `/commands/<command name>`, e.g. `http://10.243.39.62:8118/commands/stat`
The list of available commands are
```
/commands/configuration
/commands/connection_stat_reset
/commands/connections
/commands/dirs
/commands/dump
/commands/environment
/commands/get_trace_mask
/commands/hash
/commands/initial_configuration
/commands/is_read_only
/commands/last_snapshot
/commands/leader
/commands/monitor
/commands/observer_connection_stat_reset
/commands/observers
/commands/ruok
/commands/server_stats
/commands/set_trace_mask
/commands/stat_reset
/commands/stats
/commands/system_properties
/commands/voting_view
/commands/watch_summary
/commands/watches
/commands/watches_by_path
/commands/zabstate
```

## Development

### API-server integration tests

`make test` runs the fast unit suite without Kubernetes binaries.
Run `make test-envtest` for the opt-in manager and controller API-server tests. This target
installs setup-envtest from `tools/go.mod` and downloads the
`ENVTEST_K8S_VERSION` assets pinned in the Makefile into `bin/k8s`.
Missing or unusable assets fail the target instead of skipping tests.
The same target gates CI and releases.

The tagged suite verifies operator probe startup/shutdown behavior,
status-subresource isolation, stale-update conflicts, and deletion finalizers
using the repository CRD and isolated namespaces. It runs the manager in-process
without a StatefulSet controller, garbage collection, or a storage provisioner;
full reconciliation and storage behavior still require the live kind e2e suite.

### Update dependencies

The weekly `update-dependencies` workflow reads the version from the binary
archive in [Apache's ZooKeeper stable directory](https://dlcdn.apache.org/zookeeper/stable/).
It does not use Apache's current release or downgrade ZooKeeper. The
`zookeeperVersion` variable in
[`docker/zu/build.gradle.kts`](docker/zu/build.gradle.kts) controls both the
server image and the `zu` client dependency. Run `make build-zk-image` to build
both images locally. Direct builds of `docker/zookeeper-image` must pass
`--build-arg ZK_VERSION="$(./scripts/zookeeper-version.sh)"`.

Merging a version PR does not publish images or upgrade running clusters.
Publish a GitHub release to build and publish the new images, then update
`DefaultZkContainerVersion` separately if the operator should default to that
published image. Existing clusters require an explicit image-tag upgrade.

Dependabot owns application and build-tool Go dependencies, GitHub Actions
references, literal Docker image pins, and Gradle dependencies other than
ZooKeeper (see `.github/dependabot.yml`). Update the operator builder's Alpine suffix in
[`Dockerfile`](Dockerfile) manually because its tag uses `GO_VERSION`.

Go tools use `tool` directives in the isolated
[`tools/go.mod`](tools/go.mod): kustomize, controller-gen, setup-envtest, kind,
and golangci-lint. Make installs these pinned tools into `bin/`, using Go's build
cache rather than reusing potentially stale binaries. Tool updates cannot change
the operator's module graph. Run `make kustomize controller-gen setup-envtest kind
golangci-lint` to install all five tools.

The actionlint and kubeconform images are pinned in Dockerfiles under
`tools/images/`, also managed by Dependabot; CI builds local aliases from those
files instead of embedding upstream tags in shell commands.

Run `./update-deps.py` to update Go, Helm's action input version, kind node
images, envtest Kubernetes assets, and ZooKeeper.
It reads the [upstream Kubernetes release schedule](https://raw.githubusercontent.com/kubernetes/website/main/data/releases/schedule.yaml)
to select the oldest released minor that has not reached end of life, then pins the latest
published kind image and envtest assets for that minor. It does not change the
chart's support floor. Node digests are checked against the registry before
any pins are written. CI uses the pinned kind command to start each node image
and load a local test image. Schema validation derives patch versions from the
same matrix, so it follows node-image updates automatically.
Helm versions stay synchronized between CI and releases.
The Go version across all `go.mod` files in the repository and the Dockerfile's
major.minor fallback stay synchronized; CI and Makefile builds derive their Go
version from the root `go.mod`.
Go version downgrades are rejected.

Requires Go, Make, curl, Python 3.9+, `yq` v4 (Mike Farah), authenticated GitHub CLI
(`gh auth login`), and Docker CLI with Buildx. The script enables automatic Go toolchain downloads
with `GOTOOLCHAIN=auto`. All release lookups and pin matches must succeed
before build configuration is written. The script changes only the Go version
directive in `go.mod` files, not module/tool requirements or `go.sum` files;
it does not run
`go get` or `go mod tidy`. Builds, lint, and tests are left to the normal PR checks.
Finally, `make generate` regenerates code, CRDs and the Helm chart CRD;
generation failures stop the updater.
Review the diff and run the relevant CI checks before committing: stable releases
can still introduce breaking changes.

The script leaves `tools/go.sum`, tool/module requirements, and tool image
Dockerfiles untouched. Its root Dockerfile edit only synchronizes the Go-version
fallback;
base image references are left alone.
Zizmor uses the default binary version selected by its action. The script does
not change the Java version.

The e2e workflow builds source runtime images once, transfers the same images
to both kind jobs, and runs every scenario serially on each Kubernetes version.
Test waits check actual pod replacement/readiness rather than sleeping.
Per-spec timings and full output are retained as version-specific workflow
artifacts. Only HTTP 429 image-build failures receive bounded retries.

Small build-script safety tests cover Go-version updates and PR file selection,
stable ZooKeeper version parsing, and helper JVM argument/exit-code forwarding.
Run them with `python3 -B -m unittest discover -s scripts -p 'test_*.py'`;
they require only Python, Bash, and Git (no network or build-tool installation).

The `update-dependencies` workflow runs every Monday at 08:17 UTC and can also
be started manually. It updates pins and regenerates affected files before
creating or updating one PR from `automation/update-dependencies`. The workflow
does not run builds, lint, or tests: the normal PR checks perform validation.
No PR is created when nothing changes; merging remains manual.

The workflow requires the repository secret `PAT`, with Contents, Pull requests,
and Workflows read/write permissions for this repository. Workflow permission
is needed because the updater changes CI version pins. The PAT is used only
to publish the PR, allowing normal PR checks to run; release lookups use the
read-only workflow token. Scheduled runs start after the workflow is merged
into the default branch.

### Build the operator image

Requirements:
  - Go 1.25+

Use the `make` command to build the Zookeeper operator image.

```
$ make build
```
That will generate a Docker image with the format
`<latest_release_tag>-<number_of_commits_after_the_release>` (it will append-dirty if there are uncommitted changes). The image will also be tagged as `latest`.

Example image after running `make build`.

The Zookeeper operator image will be available in your Docker environment.

```
$ docker images adobe/zookeeper-operator

REPOSITORY                    TAG              IMAGE ID        CREATED         SIZE   

adobe/zookeeper-operator      0.2.15-3-dirty   2b2d5bcbedf5    10 minutes ago  41.7MB

adobe/zookeeper-operator      latest           2b2d5bcbedf5    10 minutes ago  41.7MB

```

## Published Docker Images

The official Docker images are published to both:

- **GitHub Container Registry (GHCR)**: `ghcr.io/adobe/zookeeper-operator`
- **Docker Hub**: `adobe/zookeeper-operator`
- **ZooKeeper images**: 
  - GHCR: `ghcr.io/adobe/zookeeper-operator/zookeeper`
  - Docker Hub: `adobe/zookeeper`

To pull the latest operator image:
```bash
# From GHCR (recommended)
docker pull ghcr.io/adobe/zookeeper-operator:latest

# From Docker Hub  
docker pull adobe/zookeeper-operator:latest
```

Optionally push your local build to a Docker registry:

```
docker tag adobe/zookeeper-operator [REGISTRY_HOST]:[REGISTRY_PORT]/adobe/zookeeper-operator
docker push [REGISTRY_HOST]:[REGISTRY_PORT]/adobe/zookeeper-operator
```

where:

- `[REGISTRY_HOST]` is your registry host or IP (e.g. `registry.example.com`)
- `[REGISTRY_PORT]` is your registry port (e.g. `5000`)

### Direct access to the cluster

For debugging and development you might want to access the Zookeeper cluster directly. For example, if you created the cluster with name `zookeeper` in the `default` namespace you can forward the Zookeeper port from any of the pods (e.g. `zookeeper-0`) as follows:

```
$ kubectl port-forward -n default zookeeper-0 2181:2181
```

### Run the operator locally

You can run the operator locally to help with development, testing, and debugging tasks.

The following command will run the operator locally with the default Kubernetes config file present at `$HOME/.kube/config`. Use the `--kubeconfig` flag to provide a different path.

```
$ make run-local
```

### Installation on Google Kubernetes Engine

The Operator requires elevated privileges in order to watch for the custom resources.

According to Google Container Engine docs:

> Ensure the creation of RoleBinding as it grants all the permissions included in the role that we want to create. Because of the way Container Engine checks permissions when we create a Role or ClusterRole.
>
> An example workaround is to create a RoleBinding that gives your Google identity a cluster-admin role before attempting to create additional Role or ClusterRole permissions.
>
> This is a known issue in the Beta release of Role-Based Access Control in Kubernetes and Container Engine version 1.6.

On GKE, the following command must be run before installing the operator, replacing the user with your own details.

```
$ kubectl create clusterrolebinding your-user-cluster-admin-binding --clusterrole=cluster-admin --user=your.google.cloud.email@example.org
```

##### How to build Zookeeper Operator

When you build Operator, the Exporter is built along with it.
`make build-go` - will build both Operator as well as Exporter.

##### How to use exporter

Just run zookeeper-exporter binary with -help option. It will guide you to input ZookeeperCluster YAML file. There are couple of more options to specify.
Example: `./zookeeper-exporter -i ./ZookeeperCluster.yaml -o .`
