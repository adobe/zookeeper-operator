# Build tools

`go.mod` declares tool commands and their pinned dependencies separately from the
operator module. Dependabot updates this module weekly; do not copy versions into
the Makefile or workflows.

Install tools using the matching Make targets:

```sh
make kustomize controller-gen setup-envtest kind golangci-lint
```

The targets install from this module's graph (without `@version` or `@latest`),
using automatic Go toolchain selection and Go's build cache. They ignore any
active Go workspace. The targets refresh managed binaries in `bin/` each time.
If you set `KUSTOMIZE` or `CONTROLLER_GEN` to a preinstalled executable, Make
uses that path without installing the corresponding tool.

After updating tools, run `make generate` and commit any generated changes in the
same PR. CI rejects generated-file drift. The root module and its checksums must
not change merely to install or upgrade build tools.

`images/actionlint/Dockerfile` and `images/kubeconform/Dockerfile` pin the tool
images used by workflow checks. Dependabot's Docker configuration includes both
directories. CI builds local aliases that preserve the upstream entrypoints.

The Python updater synchronizes the `go` directive in `tools/go.mod` with the
root `go.mod`, alongside Helm's action input, kind node images, and envtest
Kubernetes assets. It leaves tool/module requirements, `tools/go.sum`, and the
tool image Dockerfiles to Dependabot.
