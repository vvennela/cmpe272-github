#!/bin/sh
set -eu
while [ ! -s /run/agent/secret ]; do sleep 2; done
exec "$JAVA_HOME/bin/java" -jar /opt/agent.jar -url http://jenkins:8080/ \
  -name shuttle-tests -secret @/run/agent/secret -webSocket -workDir /home/tester
