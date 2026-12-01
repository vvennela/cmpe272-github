FROM jenkins/jenkins:lts-jdk21
USER root
RUN mkdir -p /run/agent && chown jenkins:jenkins /run/agent
USER jenkins
RUN jenkins-plugin-cli --plugins github git plain-credentials
COPY init.groovy /usr/share/jenkins/ref/init.groovy.d/01-setup.groovy
