# Copyright (c) 2018 Dell Inc., or its subsidiaries. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0

SHELL=/bin/bash -o pipefail
# Produce CRDs compatible with Kubernetes 1.16+ (using apiextensions.k8s.io/v1)
CRD_OPTIONS ?= "crd:crdVersions=v1,generateEmbeddedObjectMeta=true"

PROJECT_NAME=zookeeper-operator
EXPORTER_NAME=zookeeper-exporter
APP_NAME=zookeeper
REPO?=adobe/$(PROJECT_NAME)
TEST_REPO=testzkop/$(PROJECT_NAME)
APP_REPO?=adobe/$(APP_NAME)
# Go module path (still github.com/pravega/...), used for the -X ldflags.
# Kept separate from REPO, which is only the Docker image name.
MODULE=$(shell awk '/^module /{print $$2}' go.mod)
VERSION=$(shell git describe --always --tags --dirty | tr -d "v" | sed "s/\(.*\)-g`git rev-parse --short HEAD`/\1/")
GIT_SHA=$(shell git rev-parse --short HEAD)
# Single source of truth for the operator's builder image Go version: read the
# `go` directive from go.mod so it never drifts from what the module requires.
# Single source of truth for the operator's builder image Go version: read the
# `go` directive from go.mod so it never drifts from what the module requires.
# Trimmed to major.minor since Docker Hub's golang image only ships
# X.Y-alpineN (floating patch) tags, not go.mod's full X.Y.Z patch version.
GO_VERSION=$(shell awk '/^go /{print $$2}' go.mod | cut -d. -f1,2)
TEST_IMAGE=$(TEST_REPO)-testimages:$(VERSION)
DOCKER_TEST_PASS=testzkop@123
DOCKER_TEST_USER=testzkop
IMG?=$(REPO):$(VERSION)
.PHONY: all build check clean test
# Get the currently used golang install path (in GOPATH/bin, unless GOBIN is set)
ifeq (,$(shell go env GOBIN))
GOBIN=$(shell go env GOPATH)/bin
else
GOBIN=$(shell go env GOBIN)
endif

# Install CRDs into a cluster
# Server-side apply: the CRD exceeds the 256KiB last-applied-configuration
# annotation limit of client-side apply.
install: manifests kustomize
	$(KUSTOMIZE) build config/crd | kubectl apply --server-side -f -

# Uninstall CRDs from a cluster
uninstall: manifests kustomize
	$(KUSTOMIZE) build config/crd | kubectl delete -f -

crds: ## Generate CRDs
	- make controller-gen
	- $(CONTROLLER_GEN) $(CRD_OPTIONS) paths="./..." output:crd:artifacts:config=config/crd/bases

# Generate manifests e.g. CRD, RBAC etc.
manifests: controller-gen
	$(CONTROLLER_GEN) $(CRD_OPTIONS) rbac:roleName=manager-role webhook paths="./..." output:crd:artifacts:config=config/crd/bases

# Deploy controller in the configured Kubernetes cluster in ~/.kube/config
deploy: manifests kustomize
	cd config/manager && $(KUSTOMIZE) edit set image ghcr.io/adobe/zookeeper-operator=$(IMG)
	$(KUSTOMIZE) build config/default | kubectl apply --server-side -f -


# Deploy controller in the configured Kubernetes cluster in ~/.kube/config
deploy-test: manifests kustomize
	$(KUSTOMIZE) build config/test | kubectl apply --server-side -f -

# Undeploy controller in the configured Kubernetes cluster in ~/.kube/config
undeploy-test: manifests kustomize
	$(KUSTOMIZE) build config/test | kubectl delete --ignore-not-found -f -

# Undeploy controller in the configured Kubernetes cluster in ~/.kube/config
undeploy:
	$(KUSTOMIZE) build config/default | kubectl delete -f -

# Run go fmt against code
fmt:
	go fmt ./...

# Run go vet against code
vet:
	go vet ./...

## Location to install dependencies to
LOCALBIN ?= $(shell pwd)/bin
$(LOCALBIN):
	mkdir -p $(LOCALBIN)
## Tool Binaries
SETUP_ENVTEST = $(LOCALBIN)/setup-envtest
# Go tool directives and versions live in tools/go.mod, managed by Dependabot.
# Refresh managed binaries on every invocation. Use explicit tool paths directly.
# Disable workspace mode so the installs always use the tool module's graph.
ENVTEST_K8S_VERSION = 1.35.0
.PHONY: kustomize controller-gen kind golangci-lint
ifeq ($(origin KUSTOMIZE),undefined)
KUSTOMIZE = $(LOCALBIN)/kustomize
kustomize: $(LOCALBIN)
	GOWORK=off GOTOOLCHAIN=auto GOBIN=$(abspath $(LOCALBIN)) go -C tools install -mod=readonly sigs.k8s.io/kustomize/kustomize/v5
else
kustomize:
	@test -f "$(KUSTOMIZE)" && test -x "$(KUSTOMIZE)" || { echo "KUSTOMIZE is not executable: $(KUSTOMIZE)" >&2; exit 1; }
endif

ifeq ($(origin CONTROLLER_GEN),undefined)
CONTROLLER_GEN = $(LOCALBIN)/controller-gen
controller-gen: $(LOCALBIN)
	GOWORK=off GOTOOLCHAIN=auto GOBIN=$(abspath $(LOCALBIN)) go -C tools install -mod=readonly sigs.k8s.io/controller-tools/cmd/controller-gen
else
controller-gen:
	@test -f "$(CONTROLLER_GEN)" && test -x "$(CONTROLLER_GEN)" || { echo "CONTROLLER_GEN is not executable: $(CONTROLLER_GEN)" >&2; exit 1; }
endif

kind: $(LOCALBIN)
	GOWORK=off GOTOOLCHAIN=auto GOBIN=$(abspath $(LOCALBIN)) go -C tools install -mod=readonly sigs.k8s.io/kind

golangci-lint: $(LOCALBIN)
	GOWORK=off GOTOOLCHAIN=auto GOBIN=$(abspath $(LOCALBIN)) go -C tools install -mod=readonly github.com/golangci/golangci-lint/v2/cmd/golangci-lint

all: generate check build

generate: controller-gen kustomize
	$(CONTROLLER_GEN) object paths="./..."
	make manifests
	# sync crd generated to helm-chart
	echo '{{- if .Values.crd.create }}' > charts/zookeeper-operator/templates/zookeeper.pravega.io_zookeeperclusters_crd.yaml
	$(KUSTOMIZE) build config/helm-crd >> charts/zookeeper-operator/templates/zookeeper.pravega.io_zookeeperclusters_crd.yaml
	echo '{{- end }}' >> charts/zookeeper-operator/templates/zookeeper.pravega.io_zookeeperclusters_crd.yaml


build: test build-go build-image

build-go:
	CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build \
		-ldflags "-X $(MODULE)/pkg/version.Version=$(VERSION) -X $(MODULE)/pkg/version.GitSHA=$(GIT_SHA)" \
		-o bin/$(PROJECT_NAME)-linux-amd64 main.go
	CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build \
		-ldflags "-X $(MODULE)/pkg/version.Version=$(VERSION) -X $(MODULE)/pkg/version.GitSHA=$(GIT_SHA)" \
		-o bin/$(EXPORTER_NAME)-linux-amd64 cmd/exporter/main.go
	CGO_ENABLED=0 GOOS=darwin GOARCH=amd64 go build \
		-ldflags "-X $(MODULE)/pkg/version.Version=$(VERSION) -X $(MODULE)/pkg/version.GitSHA=$(GIT_SHA)" \
		-o bin/$(PROJECT_NAME)-darwin-amd64 main.go
	CGO_ENABLED=0 GOOS=darwin GOARCH=amd64 go build \
		-ldflags "-X $(MODULE)/pkg/version.Version=$(VERSION) -X $(MODULE)/pkg/version.GitSHA=$(GIT_SHA)" \
		-o bin/$(EXPORTER_NAME)-darwin-amd64 cmd/exporter/main.go
	CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build \
		-ldflags "-X $(MODULE)/pkg/version.Version=$(VERSION) -X $(MODULE)/pkg/version.GitSHA=$(GIT_SHA)" \
		-o bin/$(PROJECT_NAME)-windows-amd64.exe main.go
	CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build \
		-ldflags "-X $(MODULE)/pkg/version.Version=$(VERSION) -X $(MODULE)/pkg/version.GitSHA=$(GIT_SHA)" \
		-o bin/$(EXPORTER_NAME)-windows-amd64.exe cmd/exporter/main.go

build-image:
	docker build --build-arg VERSION=$(VERSION) --build-arg GIT_SHA=$(GIT_SHA) --build-arg GO_VERSION=$(GO_VERSION) -t $(REPO):$(VERSION) .
	docker tag $(REPO):$(VERSION) $(REPO):latest

# PLATFORMS defines the target platforms for the manager image be built to provide support to multiple
# architectures. (i.e. make docker-buildx IMG=myregistry/mypoperator:0.0.1). To use this option you need to:
# - be able to use docker buildx. More info: https://docs.docker.com/build/buildx/
# - have enabled BuildKit. More info: https://docs.docker.com/develop/develop-images/build_enhancements/
# - be able to push the image to your registry (i.e. if you do not set a valid value via IMG=<myregistry/image:<tag>> then the export will fail)
# To adequately provide solutions that are compatible with multiple platforms, you should consider using this option.
PLATFORMS ?= linux/arm64,linux/amd64
.PHONY: docker-buildx
docker-buildx: ## Build and push docker image for the manager for cross-platform support
	# The Dockerfile cross-compiles natively using BUILDPLATFORM + TARGETOS/TARGETARCH, so it is built directly.
	- docker buildx create --name zookeeper-builder
	docker buildx use zookeeper-builder
	docker buildx build --push --platform=$(PLATFORMS) --build-arg GO_VERSION=$(GO_VERSION) --tag $(IMG) .
	- docker buildx rm zookeeper-builder

build-zk-image:
	zk_version="$$(./scripts/zookeeper-version.sh)" && \
		docker build --build-arg ZK_VERSION="$$zk_version" -t $(APP_REPO):$(VERSION)-apache ./docker/zookeeper-image
	docker build --build-arg VERSION=$(VERSION)  --build-arg DOCKER_REGISTRY=$(DOCKER_REGISTRY) --build-arg GIT_SHA=$(GIT_SHA) \
		--build-arg BASE_IMAGE=$(APP_REPO):$(VERSION)-apache -t $(APP_REPO):$(VERSION) ./docker
	docker tag $(APP_REPO):$(VERSION) $(APP_REPO):latest

build-zk-image-swarm:
	docker build --build-arg VERSION=$(VERSION)-swarm  --build-arg DOCKER_REGISTRY=$(DOCKER_REGISTRY) --build-arg GIT_SHA=$(GIT_SHA) \
		-f ./docker/Dockerfile-swarm -t $(APP_REPO):$(VERSION)-swarm ./docker

test:
	go test $$(go list ./... | grep -v /vendor/ | grep -v -E '^$(MODULE)/test/e2e(/|$$)') -race -coverprofile=coverage.txt -covermode=atomic

.PHONY: setup-envtest test-envtest
setup-envtest: $(LOCALBIN)
	GOWORK=off GOTOOLCHAIN=auto GOBIN=$(abspath $(LOCALBIN)) go -C tools install -mod=readonly sigs.k8s.io/controller-runtime/tools/setup-envtest

test-envtest: setup-envtest
	@assets="$$("$(SETUP_ENVTEST)" use "$(ENVTEST_K8S_VERSION)" --bin-dir "$(LOCALBIN)/k8s" -p path)" && \
		test -x "$$assets/kube-apiserver" && test -x "$$assets/etcd" && test -x "$$assets/kubectl" && \
		KUBEBUILDER_ASSETS="$$assets" go test -tags=envtest . ./controllers -count=1 -v

test-e2e: test-e2e-remote

test-e2e-remote:
	make test-login
	docker build . -t $(TEST_IMAGE)
	docker push $(TEST_IMAGE)
	make deploy IMG="$(TEST_IMAGE)"
	RUN_LOCAL=false go test -v -timeout 2h ./test/e2e... -args -ginkgo.v
	make undeploy

test-e2e-local:
	make deploy-test
	RUN_LOCAL=true go test -v -timeout 2h ./test/e2e... -args -ginkgo.v
	make undeploy-test

run-local:
	go run ./main.go

login:
	@docker login -u "$(DOCKER_USER)" -p "$(DOCKER_PASS)"

test-login:
	echo "$(DOCKER_TEST_PASS)" | docker login -u "$(DOCKER_TEST_USER)" --password-stdin

push: build-image build-zk-image login
	docker push $(REPO):$(VERSION)
	docker push $(REPO):latest
	docker push $(APP_REPO):$(VERSION)
	docker push $(APP_REPO):latest

clean:
	rm -f bin/$(PROJECT_NAME)

check: check-format check-license

check-format:
	./scripts/check_format.sh

check-license:
	./scripts/check_license.sh
