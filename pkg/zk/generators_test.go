/**
 * Copyright (c) 2018 Dell Inc., or its subsidiaries. All Rights Reserved.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 */

package zk_test

import (
	"crypto/sha256"
	"encoding/xml"
	"fmt"
	"math"
	"strings"

	log "github.com/sirupsen/logrus"
	policyv1 "k8s.io/api/policy/v1"

	appsv1 "k8s.io/api/apps/v1"
	v1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	"github.com/pravega/zookeeper-operator/api/v1beta1"
	"github.com/pravega/zookeeper-operator/pkg/utils"
	"github.com/pravega/zookeeper-operator/pkg/zk"

	. "github.com/onsi/ginkgo"
	. "github.com/onsi/gomega"
)

var _ = Describe("Generators Spec", func() {

	Context("Startup probe", func() {
		startupProbe := func(liveness *v1beta1.Probe) *v1.Probe {
			z := &v1beta1.ZookeeperCluster{}
			z.Spec.Probes = &v1beta1.Probes{LivenessProbe: liveness}
			z.WithDefaults()
			return zk.MakeStatefulSet(z).Spec.Template.Spec.Containers[0].StartupProbe
		}

		It("should give a default cluster 300s to start", func() {
			Ω(startupProbe(nil)).To(Equal(&v1.Probe{
				PeriodSeconds:    5,
				TimeoutSeconds:   10,
				FailureThreshold: 60,
				ProbeHandler:     v1.ProbeHandler{Exec: &v1.ExecAction{Command: []string{"zookeeperLive.sh"}}},
			}))
		})

		It("should keep a longer time that the liveness probe allowed", func() {
			// 600 + 3 * 10 = 630s
			probe := startupProbe(&v1beta1.Probe{InitialDelaySeconds: 600, PeriodSeconds: 10, FailureThreshold: 3})
			Ω(probe.FailureThreshold).To(BeEquivalentTo(126))
		})

		It("should use the Kubernetes defaults for unset liveness fields, and round up", func() {
			// 301 + 3 * 10 = 331s
			probe := startupProbe(&v1beta1.Probe{InitialDelaySeconds: 301})
			Ω(probe.FailureThreshold).To(BeEquivalentTo(67))
		})

		It("should not overflow", func() {
			probe := startupProbe(&v1beta1.Probe{PeriodSeconds: math.MaxInt32, FailureThreshold: math.MaxInt32})
			Ω(probe.FailureThreshold).To(BeEquivalentTo(math.MaxInt32))
		})
	})

	Context("Logging configuration", func() {
		const hashAnnotation = "zookeeper.pravega.io/logback-hash"

		It("should preserve the default Logback XML exactly", func() {
			z := &v1beta1.ZookeeperCluster{}
			z.WithDefaults()
			Ω(zk.MakeConfigMap(z).Data["logback.xml"]).To(Equal(`<?xml version="1.0" encoding="UTF-8"?>
<configuration>
  <appender name="CONSOLE" class="ch.qos.logback.core.ConsoleAppender">
    <encoder>
      <pattern>%d{ISO8601} [myid:%X{myid}] - %-5p [%t:%C{1}@%L] - %m%n</pattern>
    </encoder>
    <filter class="ch.qos.logback.classic.filter.ThresholdFilter">
      <level>INFO</level>
    </filter>
  </appender>
  <logger name="org.apache.zookeeper" level="INFO"/>
  <logger name="org.eclipse.jetty" level="INFO"/>
  <root level="INFO">
    <appender-ref ref="CONSOLE" />
  </root>
</configuration>
`))
		})

		It("should render the requested thresholds and encoder as valid XML", func() {
			for _, logging := range []v1beta1.LoggingConfig{
				{Level: "WARN", Format: "text"},
				{Level: "DEBUG", Format: "text"},
				{Level: "INFO", Format: "json"},
			} {
				z := &v1beta1.ZookeeperCluster{}
				z.Spec.Logging = logging
				z.WithDefaults()
				var cfg struct {
					Appender struct {
						Encoder struct {
							Class   string `xml:"class,attr"`
							Pattern string `xml:"pattern"`
						} `xml:"encoder"`
						Filter struct {
							Level string `xml:"level"`
						} `xml:"filter"`
					} `xml:"appender"`
					Loggers []struct {
						Name  string `xml:"name,attr"`
						Level string `xml:"level,attr"`
					} `xml:"logger"`
					Root struct {
						Level string `xml:"level,attr"`
					} `xml:"root"`
				}
				Ω(xml.Unmarshal([]byte(zk.MakeConfigMap(z).Data["logback.xml"]), &cfg)).To(Succeed())
				Ω(cfg.Root.Level).To(Equal(logging.Level))
				Ω(cfg.Appender.Filter.Level).To(Equal(logging.Level))
				Ω(cfg.Loggers).To(HaveLen(2))
				Ω(cfg.Loggers[0].Name).To(Equal("org.apache.zookeeper"))
				Ω(cfg.Loggers[1].Name).To(Equal("org.eclipse.jetty"))
				for _, logger := range cfg.Loggers {
					Ω(logger.Level).To(Equal(logging.Level))
				}
				if logging.Format == "json" {
					Ω(cfg.Appender.Encoder.Class).To(Equal("ch.qos.logback.classic.encoder.JsonEncoder"))
					Ω(cfg.Appender.Encoder.Pattern).To(BeEmpty())
				} else {
					Ω(cfg.Appender.Encoder.Pattern).To(Equal("%d{ISO8601} [myid:%X{myid}] - %-5p [%t:%C{1}@%L] - %m%n"))
				}
			}
		})

		It("should apply omitted logging defaults without writing them to the cluster", func() {
			z := &v1beta1.ZookeeperCluster{}
			z.Spec.Logging.Level = "WARN"
			z.WithDefaults()
			Ω(zk.MakeConfigMap(z).Data["logback.xml"]).To(ContainSubstring(`<root level="WARN">`))
			Ω(zk.MakeConfigMap(z).Data["logback.xml"]).To(ContainSubstring("<pattern>"))
			Ω(z.Spec.Logging).To(Equal(v1beta1.LoggingConfig{Level: "WARN"}))

			z.Spec.Logging = v1beta1.LoggingConfig{Format: "json"}
			Ω(zk.MakeConfigMap(z).Data["logback.xml"]).To(ContainSubstring(`<root level="INFO">`))
			Ω(zk.MakeConfigMap(z).Data["logback.xml"]).To(ContainSubstring("ch.qos.logback.classic.encoder.JsonEncoder"))
			Ω(z.Spec.Logging).To(Equal(v1beta1.LoggingConfig{Format: "json"}))
		})

		It("should change the pod template only when effective logging changes", func() {
			z := &v1beta1.ZookeeperCluster{}
			z.WithDefaults()
			defaultTemplate := zk.MakeStatefulSet(z).Spec.Template
			Ω(defaultTemplate.Annotations).To(BeNil())

			z.Spec.Logging.Level = "WARN"
			warnTemplate := zk.MakeStatefulSet(z).Spec.Template
			digest := sha256.Sum256([]byte(zk.MakeConfigMap(z).Data["logback.xml"]))
			Ω(warnTemplate.Annotations).To(HaveKeyWithValue(hashAnnotation, fmt.Sprintf("%x", digest)))
			Ω(zk.MakeStatefulSet(z).Spec.Template).To(Equal(warnTemplate))
			Ω(z.Spec.Pod.Annotations).To(BeNil())

			z.Spec.Conf.AdditionalConfig = map[string]string{"tcpKeepAlive": "true"}
			Ω(zk.MakeStatefulSet(z).Spec.Template).To(Equal(warnTemplate))

			z.Spec.Logging.Format = "json"
			Ω(zk.MakeStatefulSet(z).Spec.Template.Annotations[hashAnnotation]).NotTo(Equal(warnTemplate.Annotations[hashAnnotation]))

			z.Spec.Logging = v1beta1.LoggingConfig{Level: "INFO", Format: "text"}
			Ω(zk.MakeStatefulSet(z).Spec.Template).To(Equal(defaultTemplate))
		})

		It("should project the pod's own logging configuration instead of the mutable ConfigMap", func() {
			z := &v1beta1.ZookeeperCluster{ObjectMeta: metav1.ObjectMeta{Name: "example"}}
			z.Spec.Logging.Level = "WARN"
			z.WithDefaults()
			template := zk.MakeStatefulSet(z).Spec.Template
			var conf v1.Volume
			for _, volume := range template.Spec.Volumes {
				if volume.Name == "conf" {
					conf = volume
				}
			}
			Ω(conf.Projected).NotTo(BeNil())
			Ω(conf.Projected.Sources).To(HaveLen(2))
			source := conf.Projected.Sources[0].ConfigMap
			Ω(source).NotTo(BeNil())
			Ω(source.Name).To(Equal(z.ConfigMapName()))
			for _, item := range source.Items {
				Ω(item.Path).NotTo(Equal("logback.xml"))
			}
			downward := conf.Projected.Sources[1].DownwardAPI
			Ω(downward).NotTo(BeNil())
			Ω(downward.Items).To(HaveLen(1))
			Ω(downward.Items[0].Path).To(Equal("logback.xml"))
			Ω(downward.Items[0].FieldRef.FieldPath).To(Equal("metadata.annotations['zookeeper.pravega.io/logback-config']"))
			Ω(template.Annotations["zookeeper.pravega.io/logback-config"]).To(ContainSubstring(`<root level="WARN">`))

			z.Spec.Logging.Level = "DEBUG"
			Ω(zk.MakeConfigMap(z).Data["logback.xml"]).To(ContainSubstring(`<root level="DEBUG">`))
			Ω(template.Annotations["zookeeper.pravega.io/logback-config"]).To(ContainSubstring(`<root level="WARN">`))
		})

		It("should preserve user annotations without mutating the CR annotation map", func() {
			z := &v1beta1.ZookeeperCluster{}
			z.WithDefaults()
			z.Spec.Pod.Annotations = map[string]string{"custom": "keep", hashAnnotation: "user-value"}
			original := z.DeepCopy()
			Ω(zk.MakeStatefulSet(z).Spec.Template.Annotations).To(Equal(map[string]string{"custom": "keep"}))
			Ω(z.Spec.Pod.Annotations).To(Equal(original.Spec.Pod.Annotations))

			z.Spec.Logging.Level = "WARN"
			annotations := zk.MakeStatefulSet(z).Spec.Template.Annotations
			Ω(annotations).To(HaveKeyWithValue("custom", "keep"))
			Ω(annotations[hashAnnotation]).NotTo(Equal("user-value"))
			Ω(z.Spec.Pod.Annotations).To(Equal(original.Spec.Pod.Annotations))
		})
	})

	Context("#MakeConfigMap", func() {
		var cm *v1.ConfigMap

		Context("with defaults", func() {
			var cfg string

			BeforeEach(func() {
				z := &v1beta1.ZookeeperCluster{
					ObjectMeta: metav1.ObjectMeta{
						Name:      "example",
						Namespace: "default",
					},
					Spec: v1beta1.ZookeeperClusterSpec{
						Labels: map[string]string{
							"exampleLabel": "exampleValue",
						},
						Conf: v1beta1.ZookeeperConfig{
							AdditionalConfig: map[string]string{
								"tcpKeepAlive": "true",
							},
						},
					},
				}
				z.WithDefaults()
				cm = zk.MakeConfigMap(z)
			})

			It("should have custom labels set", func() {
				Ω(cm.GetLabels()).To(HaveKeyWithValue(
					"exampleLabel",
					"exampleValue"))
			})

			Context("zoo.cfg", func() {
				BeforeEach(func() {
					cfg = cm.Data["zoo.cfg"]
				})

				It("should have a datadir of '/data'", func() {
					Ω(cfg).To(ContainSubstring("dataDir=/data\n"))
				})

				It("should set standaloneEnabled to 'false'", func() {
					Ω(cfg).To(ContainSubstring("standaloneEnabled=false\n"))
				})

				It("should set reconfigEnabled to 'true'", func() {
					Ω(cfg).To(ContainSubstring("reconfigEnabled=true\n"))
				})

				It("should set skipACL to 'yes'", func() {
					Ω(cfg).To(ContainSubstring("skipACL=yes"))
				})

				It("should set initLimit to '10'", func() {
					Ω(cfg).To(ContainSubstring("initLimit=10\n"))
				})

				It("should set tickTime to '2000'", func() {
					Ω(cfg).To(ContainSubstring("tickTime=2000\n"))
				})

				It("should set syncLimit to '2'", func() {
					Ω(cfg).To(ContainSubstring("syncLimit=2\n"))
				})

				It("should set additional configuration tcpKeepAlive to 'true'", func() {
					Ω(cfg).To(ContainSubstring("tcpKeepAlive=true\n"))
				})

				It("should have a dynamicConfigFile", func() {
					Ω(cfg).
						To(ContainSubstring(
							"dynamicConfigFile=/data/zoo.cfg.dynamic\n"))
				})
			})

			Context("env.sh", func() {
				BeforeEach(func() {
					cfg = cm.Data["env.sh"]
				})

				It("should set the DOMAIN to the headless domain", func() {
					Ω(cfg).
						To(ContainSubstring(
							"DOMAIN=example-headless.default.svc.cluster.local\n"))
				})

				It("should set the QUORUM_PORT", func() {
					Ω(cfg).To(ContainSubstring("QUORUM_PORT=2888\n"))
				})

				It("should set the CLIENT_HOST", func() {
					Ω(cfg).To(ContainSubstring("CLIENT_HOST=example-client\n"))
				})

				It("should set the CLIENT_PORT", func() {
					Ω(cfg).To(ContainSubstring("CLIENT_PORT=2181\n"))
				})

				It("should set the ADMIN_SERVER_HOST", func() {
					Ω(cfg).To(ContainSubstring("ADMIN_SERVER_HOST=example-admin-server\n"))
				})

				It("should set the ADMIN_SERVER_PORT", func() {
					Ω(cfg).To(ContainSubstring("ADMIN_SERVER_PORT=8080\n"))
				})

				It("should set the LEADER_PORT", func() {
					Ω(cfg).To(ContainSubstring("LEADER_PORT=3888\n"))
				})

			})

			Context("Logback config", func() {
				It("should contain logback.xml and logback-quiet.xml in ConfigMap Data", func() {
					Ω(cm.Data).To(HaveKey("logback.xml"))
					Ω(cm.Data).To(HaveKey("logback-quiet.xml"))
				})

				It("should have logback.xml with root and loggers at INFO", func() {
					cfg := cm.Data["logback.xml"]
					Ω(cfg).To(ContainSubstring("<root level=\"INFO\">"))
					Ω(cfg).To(ContainSubstring("<logger name=\"org.apache.zookeeper\" level=\"INFO\"/>"))
					Ω(cfg).To(ContainSubstring("<logger name=\"org.eclipse.jetty\" level=\"INFO\"/>"))
				})

				It("should send quiet ERROR logging to stderr", func() {
					cfg := cm.Data["logback-quiet.xml"]
					Ω(cfg).To(ContainSubstring("<root level=\"ERROR\">"))
					Ω(cfg).To(ContainSubstring("<logger name=\"org.apache.zookeeper\" level=\"ERROR\"/>"))
					Ω(cfg).To(ContainSubstring("<logger name=\"org.eclipse.jetty\" level=\"ERROR\"/>"))
					Ω(cfg).To(ContainSubstring("<target>System.err</target>"))
				})
			})
		})
		Context("with overridden kubernetes cluster domain", func() {
			var cfg string

			BeforeEach(func() {
				z := &v1beta1.ZookeeperCluster{
					ObjectMeta: metav1.ObjectMeta{
						Name:      "example",
						Namespace: "default",
					},
					Spec: v1beta1.ZookeeperClusterSpec{
						KubernetesClusterDomain: "foo.bar",
					},
				}
				z.WithDefaults()
				cm = zk.MakeConfigMap(z)
			})

			Context("env.sh", func() {
				BeforeEach(func() {
					cfg = cm.Data["env.sh"]
				})

				It("should set the DOMAIN to the overridden headless domain", func() {
					Ω(cfg).
						To(ContainSubstring(
							"DOMAIN=example-headless.default.svc.foo.bar\n"))
				})

			})
		})
	})

	Context("#MakeStatefulSet", func() {
		var sts *appsv1.StatefulSet

		Context("with defaults", func() {

			BeforeEach(func() {
				z := &v1beta1.ZookeeperCluster{
					ObjectMeta: metav1.ObjectMeta{
						Name:      "example",
						Namespace: "default",
					},
					Spec: v1beta1.ZookeeperClusterSpec{
						Labels: map[string]string{
							"exampleLabel": "exampleValue",
						},
					},
				}
				z.WithDefaults()
				sts = zk.MakeStatefulSet(z)
			})

			It("should have custom labels set", func() {
				Ω(sts.GetLabels()).To(HaveKeyWithValue(
					"exampleLabel",
					"exampleValue"))
			})

			It("should have custom labels set on pods", func() {
				Ω(sts.Spec.Template.ObjectMeta.Labels).To(HaveKeyWithValue(
					"exampleLabel",
					"exampleValue"))
			})

			It("should have blank topologySpreadConstraints", func() {
				Ω(sts.Spec.Template.Spec.TopologySpreadConstraints).To(HaveLen(0))
			})
		})

		Context("with pod policy annotations", func() {

			BeforeEach(func() {
				z := &v1beta1.ZookeeperCluster{
					ObjectMeta: metav1.ObjectMeta{
						Name:      "example",
						Namespace: "default",
					},
					Spec: v1beta1.ZookeeperClusterSpec{
						Pod: v1beta1.PodPolicy{
							Annotations: map[string]string{
								"example-annotation": "example-value",
							},
						},
					},
				}
				z.WithDefaults()
				sts = zk.MakeStatefulSet(z)
			})

			It("should have custom labels set on pods", func() {
				Ω(sts.Spec.Template.ObjectMeta.Annotations).To(HaveKeyWithValue(
					"example-annotation",
					"example-value"))
			})
		})
	})

	Context("#MakeStatefulSet with Ephemeral storage", func() {
		var sts *appsv1.StatefulSet

		Context("with defaults", func() {

			BeforeEach(func() {
				z := &v1beta1.ZookeeperCluster{
					ObjectMeta: metav1.ObjectMeta{
						Name:      "example",
						Namespace: "default",
					},
					Spec: v1beta1.ZookeeperClusterSpec{},
				}
				z.Spec = v1beta1.ZookeeperClusterSpec{
					StorageType: "ephemeral",
				}
				z.WithDefaults()
				sts = zk.MakeStatefulSet(z)
			})
			It("Checking the sts spec contains volumesource as EmptyDir", func() {
				Ω(strings.ContainsAny(fmt.Sprintf("%v", sts.Spec.Template.Spec.Volumes), "EmptyDirVolumeSource")).Should(Equal(true))
			})
		})
	})
	Context("#MakeStatefulSet with non default service account", func() {
		var sts *appsv1.StatefulSet

		Context("with defaults", func() {

			BeforeEach(func() {
				z := &v1beta1.ZookeeperCluster{
					ObjectMeta: metav1.ObjectMeta{
						Name:      "example",
						Namespace: "default",
					},
					Spec: v1beta1.ZookeeperClusterSpec{},
				}
				z.Spec.Pod.ServiceAccountName = "zookeeper"
				z.WithDefaults()
				zk.MakeServiceAccount(z)
				sts = zk.MakeStatefulSet(z)
			})
			It("Checking the sts service account", func() {
				Ω(sts.Spec.Template.Spec.ServiceAccountName).To(Equal("zookeeper"))
			})
		})
	})

	Context("#MakeStatefulSet with init containers", func() {
		var sts *appsv1.StatefulSet

		Context("with defaults", func() {

			BeforeEach(func() {
				z := &v1beta1.ZookeeperCluster{
					ObjectMeta: metav1.ObjectMeta{
						Name:      "example",
						Namespace: "default",
					},
					Spec: v1beta1.ZookeeperClusterSpec{},
				}
				z.WithDefaults()
				z.Spec.InitContainers = []v1.Container{
					v1.Container{
						Name:    "testing",
						Image:   "dummy-image",
						Command: []string{"sh", "-c", "ls;pwd"},
					},
				}
				sts = zk.MakeStatefulSet(z)
			})
			It("Checking the init containers", func() {
				log.Printf("init container is %v", sts.Spec.Template.Spec)
				Ω(sts.Spec.Template.Spec.InitContainers[0].Name).To(Equal("testing"))
				Ω(sts.Spec.Template.Spec.InitContainers[0].Image).To(Equal("dummy-image"))
			})
		})
	})

	Context("#MakeClientService", func() {
		var s *v1.Service
		var domainName string

		BeforeEach(func() {
			domainName = "zk.com."
			z := &v1beta1.ZookeeperCluster{
				ObjectMeta: metav1.ObjectMeta{
					Name:      "example",
					Namespace: "default",
				},
				Spec: v1beta1.ZookeeperClusterSpec{
					DomainName: domainName,
					Labels: map[string]string{
						"exampleLabel": "exampleValue",
					},
					ClientService: v1beta1.ClientServicePolicy{
						Annotations: map[string]string{
							"exampleAnnotation": "exampleValue",
						},
					},
				},
			}
			z.WithDefaults()
			s = zk.MakeClientService(z)
		})

		It("should have a client port", func() {
			p, err := utils.ServicePortByName(s.Spec.Ports, "tcp-client")
			Ω(err).To(BeNil())
			Ω(p.Port).To(BeEquivalentTo(2181))
		})

		It("should have a client svc name", func() {
			Ω(s.GetName()).To(Equal("example-client"))
		})

		It("should have a client svc name", func() {
			Ω(s.Spec.Selector["app"]).To(Equal("example"))
		})

		It("should not set the dns annotation", func() {
			Expect(s.GetAnnotations()).NotTo(HaveKey("external-dns.alpha.kubernetes.io/hostname"))
		})

		It("should have custom labels set", func() {
			Ω(s.GetLabels()).To(HaveKeyWithValue(
				"exampleLabel",
				"exampleValue"))
		})

		It("should have custom annotations set", func() {
			Ω(s.GetAnnotations()).To(HaveKeyWithValue(
				"exampleAnnotation",
				"exampleValue"))
		})
	})

	Context("#MakeHeadlessService", func() {
		var s *v1.Service
		var domainName string

		BeforeEach(func() {
			domainName = "zk.com."
			z := &v1beta1.ZookeeperCluster{
				ObjectMeta: metav1.ObjectMeta{
					Name:      "example",
					Namespace: "default",
				},
				Spec: v1beta1.ZookeeperClusterSpec{
					DomainName: domainName,
					Labels: map[string]string{
						"exampleLabel": "exampleValue",
					},
					HeadlessService: v1beta1.HeadlessServicePolicy{
						Annotations: map[string]string{
							"exampleAnnotation": "exampleValue",
						},
					},
				},
			}
			z.WithDefaults()
			s = zk.MakeHeadlessService(z)
		})

		It("should have a client port", func() {
			p, err := utils.ServicePortByName(s.Spec.Ports, "tcp-client")
			Ω(err).To(BeNil())
			Ω(p.Port).To(BeEquivalentTo(2181))
		})

		It("should have a quorum port", func() {
			p, err := utils.ServicePortByName(s.Spec.Ports, "tcp-quorum")
			Ω(err).To(BeNil())
			Ω(p.Port).To(BeEquivalentTo(2888))
		})

		It("should have a leader port", func() {
			p, err := utils.ServicePortByName(s.Spec.Ports, "tcp-leader-election")
			Ω(err).To(BeNil())
			Ω(p.Port).To(BeEquivalentTo(3888))
		})

		It("should have a metrics port", func() {
			p, err := utils.ServicePortByName(s.Spec.Ports, "tcp-metrics")
			Ω(err).To(BeNil())
			Ω(p.Port).To(BeEquivalentTo(7000))
		})

		It("should have a client svc name", func() {
			Ω(s.GetName()).To(Equal("example-headless"))
		})

		It("should have a client svc name", func() {
			Ω(s.Spec.Selector["app"]).To(Equal("example"))
		})

		It("should set the dns annotation", func() {
			Expect(s.GetAnnotations()).To(HaveKeyWithValue(
				"external-dns.alpha.kubernetes.io/hostname",
				"example-headless.zk.com."))
		})

		It("should have custom labels set", func() {
			Ω(s.GetLabels()).To(HaveKeyWithValue(
				"exampleLabel",
				"exampleValue"))
		})

		It("should have custom annotations set", func() {
			Ω(s.GetAnnotations()).To(HaveKeyWithValue(
				"exampleAnnotation",
				"exampleValue"))
		})
	})

	Context("#MakeHeadlessService dnsname without dot", func() {
		var s *v1.Service
		var domainName string

		BeforeEach(func() {
			domainName = "zkcom"
			z := &v1beta1.ZookeeperCluster{
				ObjectMeta: metav1.ObjectMeta{
					Name:      "example",
					Namespace: "default",
				},
				Spec: v1beta1.ZookeeperClusterSpec{
					DomainName: domainName,
				},
			}
			z.WithDefaults()
			s = zk.MakeHeadlessService(z)
		})

		It("should set the dns annotation", func() {
			Expect(s.GetAnnotations()).To(HaveKeyWithValue(
				"external-dns.alpha.kubernetes.io/hostname",
				"example-headless.zkcom."))
		})
	})

	Context("#MakeAdminServerService", func() {
		var s *v1.Service

		BeforeEach(func() {
			z := &v1beta1.ZookeeperCluster{
				ObjectMeta: metav1.ObjectMeta{
					Name:      "example",
					Namespace: "default",
				},
				Spec: v1beta1.ZookeeperClusterSpec{
					Labels: map[string]string{
						"exampleLabel": "exampleValue",
					},
					AdminServerService: v1beta1.AdminServerServicePolicy{
						Annotations: map[string]string{
							"exampleAnnotation": "exampleValue",
						},
					},
				},
			}
			z.WithDefaults()
			s = zk.MakeAdminServerService(z)
		})

		It("should have an admin server port", func() {
			p, err := utils.ServicePortByName(s.Spec.Ports, "tcp-admin-server")
			Ω(err).To(BeNil())
			Ω(p.Port).To(BeEquivalentTo(8080))
		})

		It("should have an admin server svc name", func() {
			Ω(s.GetName()).To(Equal("example-admin-server"))
		})

		It("should have a client svc name", func() {
			Ω(s.Spec.Selector["app"]).To(Equal("example"))
		})

		It("should have custom labels set", func() {
			Ω(s.GetLabels()).To(HaveKeyWithValue(
				"exampleLabel",
				"exampleValue"))
		})

		It("should have custom annotations set", func() {
			Ω(s.GetAnnotations()).To(HaveKeyWithValue(
				"exampleAnnotation",
				"exampleValue"))
		})

		It("should have no LoadBalancer attached by default", func() {
			Ω(s.Spec.Type).NotTo(Equal(v1.ServiceTypeLoadBalancer))
		})
	})

	Context("#MakeAdminServerService external with LoadBalancer", func() {
		var s *v1.Service

		BeforeEach(func() {
			z := &v1beta1.ZookeeperCluster{
				ObjectMeta: metav1.ObjectMeta{
					Name:      "example",
					Namespace: "default",
				},
				Spec: v1beta1.ZookeeperClusterSpec{
					AdminServerService: v1beta1.AdminServerServicePolicy{
						External: true,
					},
				},
			}
			z.WithDefaults()
			s = zk.MakeAdminServerService(z)
		})

		It("should have LoadBalancer attached", func() {
			Ω(s.Spec.Type).To(Equal(v1.ServiceTypeLoadBalancer))
		})
	})

	Context("#MakePodDisruptionBudget", func() {
		var pdb *policyv1.PodDisruptionBudget
		var domainName string
		var zkClusterName string

		BeforeEach(func() {
			domainName = "zk.com."
			z := &v1beta1.ZookeeperCluster{
				ObjectMeta: metav1.ObjectMeta{
					Name:      "example",
					Namespace: "default",
				},
				Spec: v1beta1.ZookeeperClusterSpec{
					DomainName: domainName,
					Labels: map[string]string{
						"exampleLabel": "exampleValue",
					},
				},
			}
			z.WithDefaults()
			pdb = zk.MakePodDisruptionBudget(z)
			zkClusterName = z.GetName()
		})

		It("should have kind PodDisruptionBudget", func() {
			Ω(pdb.GetObjectKind().GroupVersionKind().Kind).To(Equal("PodDisruptionBudget"))
		})

		It("should have selector is zookeeper cluster name", func() {
			Ω(pdb.Spec.Selector.MatchLabels["app"]).To(BeEquivalentTo(zkClusterName))
		})

		It("should have custom labels set", func() {
			Ω(pdb.GetLabels()).To(HaveKeyWithValue(
				"exampleLabel",
				"exampleValue"))
		})
	})
})
