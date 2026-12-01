import jenkins.model.Jenkins
import jenkins.model.GlobalConfiguration
import jenkins.model.JenkinsLocationConfiguration
import hudson.security.HudsonPrivateSecurityRealm
import hudson.security.FullControlOnceLoggedInAuthorizationStrategy
import hudson.model.FreeStyleProject
import hudson.tasks.Shell
import hudson.tasks.ArtifactArchiver
import hudson.plugins.git.GitSCM
import hudson.plugins.git.UserRemoteConfig
import hudson.plugins.git.BranchSpec
import hudson.tasks.LogRotator
import com.cloudbees.jenkins.GitHubPushTrigger
import com.cloudbees.plugins.credentials.SystemCredentialsProvider
import com.cloudbees.plugins.credentials.CredentialsScope
import com.cloudbees.plugins.credentials.domains.Domain
import org.jenkinsci.plugins.plaincredentials.impl.StringCredentialsImpl
import org.jenkinsci.plugins.github.config.GitHubPluginConfig
import org.jenkinsci.plugins.github.config.HookSecretConfig
import hudson.util.Secret

def jenkins = Jenkins.get()
def password = new File('/run/jenkins-secrets/admin-password').text.trim()
def webhookSecret = new File('/run/jenkins-secrets/webhook-secret').text.trim()
assert password && webhookSecret
if (!(jenkins.securityRealm instanceof HudsonPrivateSecurityRealm)) {
    def realm = new HudsonPrivateSecurityRealm(false)
    realm.createAccount('admin', password)
    jenkins.setSecurityRealm(realm)
}
def authorization = new FullControlOnceLoggedInAuthorizationStrategy()
authorization.setAllowAnonymousRead(false)
jenkins.setAuthorizationStrategy(authorization)
jenkins.setNumExecutors(0)
jenkins.setSlaveAgentPort(-1)
JenkinsLocationConfiguration.get().setUrl('http://localhost:8080/')

def store = SystemCredentialsProvider.getInstance().getStore()
def credential = new StringCredentialsImpl(CredentialsScope.SYSTEM,
    'github-webhook-secret', 'GitHub webhook signature secret', Secret.fromString(webhookSecret))
def existing = store.getCredentials(Domain.global()).find { it.id == credential.id }
if (existing) {
    store.updateCredentials(Domain.global(), existing, credential)
} else {
    store.addCredentials(Domain.global(), credential)
}
def github = GlobalConfiguration.all().get(GitHubPluginConfig.class)
github.setHookSecretConfig(new HookSecretConfig(credential.id))
github.save()

def label = 'shuttle-tests'
if (!jenkins.getNode(label)) {
    def agent = new hudson.slaves.DumbSlave(label, '/home/tester',
        new hudson.slaves.JNLPLauncher(true))
    agent.setNumExecutors(1)
    agent.setMode(hudson.model.Node.Mode.EXCLUSIVE)
    jenkins.addNode(agent)
}
new File('/run/agent/secret').text = jenkins.getNode(label).toComputer().getJnlpMac()

def job = jenkins.getItem('jenkinsJob') ?: jenkins.createProject(FreeStyleProject.class, 'jenkinsJob')
job.setDescription('Test main with PostgreSQL and Chromium. Deploy the tested revision when a target is configured.')
job.setAssignedLabel(jenkins.getLabel(label))
job.setScm(new GitSCM(
    [new UserRemoteConfig('https://github.com/vvennela/cmpe272-github.git', null, null, null)],
    [new BranchSpec('*/main')], false, [], null, null, []))
job.addTrigger(new GitHubPushTrigger())
job.addTrigger(new hudson.triggers.SCMTrigger('H/5 * * * *'))
job.setConcurrentBuild(false)
job.setBuildDiscarder(new LogRotator(-1, 20, -1, 10))
job.buildersList.clear()
job.buildersList.add(new Shell('''set -eu
sh ci/run.sh
mkdir -p dist
git rev-parse HEAD > dist/commit.txt
if [ -s /run/deploy/render-hook ]; then
    python deploy/release.py
fi
'''))
job.publishersList.clear()
job.publishersList.add(new ArtifactArchiver('dist/commit.txt'))
job.save()
jenkins.save()
