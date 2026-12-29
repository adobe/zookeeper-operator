// Copyright 2026 Adobe. All rights reserved.
// Licensed under the Apache License, Version 2.0.

package e2e

import (
	. "github.com/onsi/ginkgo"
	. "github.com/onsi/gomega"
	api "github.com/pravega/zookeeper-operator/api/v1beta1"
	zk_e2eutil "github.com/pravega/zookeeper-operator/pkg/test/e2e/e2eutil"
)

// No pod of these clusters is ready while ZooKeeper starts, so the headless
// Service has no address and a new member waits the full DNS timeout. The
// probes must not restart it meanwhile.
var _ = Describe("Start zk clusters with no ready pod", func() {
	create := func(replicas int32) *api.ZookeeperCluster {
		cluster := zk_e2eutil.NewDefaultCluster(testNamespace)
		cluster.WithDefaults()
		cluster.Status.Init()
		cluster.Spec.Replicas = replicas
		cluster.Spec.Persistence.VolumeReclaimPolicy = "Delete"
		zk, err := zk_e2eutil.CreateCluster(ctx, logger, k8sClient, cluster)
		Expect(err).NotTo(HaveOccurred())
		Expect(zk_e2eutil.WaitForClusterToBecomeReady(ctx, logger, k8sClient, zk, int(replicas))).To(Succeed())
		return zk
	}
	expectNoRestarts := func(zk *api.ZookeeperCluster) {
		pods, err := zk_e2eutil.GetPods(ctx, k8sClient, zk)
		Expect(err).NotTo(HaveOccurred())
		Expect(pods.Items).To(HaveLen(int(zk.Spec.Replicas)))
		for _, pod := range pods.Items {
			Expect(pod.Status.ContainerStatuses).NotTo(BeEmpty())
			for _, status := range pod.Status.ContainerStatuses {
				Expect(status.RestartCount).To(BeZero(), "%s/%s", pod.Name, status.Name)
			}
		}
	}
	zkCli := func(command ...string) string {
		stdout, stderr, err := zk_e2eutil.PodExec(ctx, cfg, testNamespace, "zookeeper-0", "zookeeper",
			append([]string{"zkCli.sh", "-server", "localhost:2181"}, command...))
		Expect(err).NotTo(HaveOccurred(), stderr)
		return stdout
	}
	destroy := func(zk *api.ZookeeperCluster) {
		Expect(zk_e2eutil.DeleteCluster(ctx, logger, k8sClient, zk)).To(Succeed())
		Expect(zk_e2eutil.WaitForClusterToTerminate(ctx, logger, k8sClient, zk)).To(Succeed())
	}

	It("should not restart the only replica, when new and when its pod is replaced", func() {
		zk := create(1)
		expectNoRestarts(zk)

		Expect(zk_e2eutil.DeletePods(ctx, logger, k8sClient, zk, 1)).To(Succeed())
		expectNoRestarts(zk)
		destroy(zk)
	})

	It("should recover 3 replicas with their data after all pods are deleted", func() {
		zk := create(3)
		expectNoRestarts(zk)
		zkCli("create", "/e2e-restart", "kept")

		Expect(zk_e2eutil.DeletePods(ctx, logger, k8sClient, zk, 3)).To(Succeed())
		expectNoRestarts(zk)
		Expect(zkCli("get", "/e2e-restart")).To(ContainSubstring("kept"))
		destroy(zk)
	})
})
