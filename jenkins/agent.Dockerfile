FROM jenkins/inbound-agent:jdk21 AS remoting
FROM shuttlescope-ci:local
COPY --from=remoting /opt/java/openjdk /opt/java/openjdk
COPY --from=remoting /usr/share/jenkins/agent.jar /opt/agent.jar
ENV JAVA_HOME=/opt/java/openjdk
COPY jenkins/start-agent.sh /opt/start-agent.sh
ENTRYPOINT ["/bin/sh", "/opt/start-agent.sh"]
