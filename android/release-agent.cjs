#!/usr/bin/env node
// SPDX-License-Identifier: Apache-2.0
// Install this reviewed file outside the checkout. Never self-update the signing service.
'use strict';
const fs = require('node:fs');
const {join, dirname, delimiter} = require('node:path');
const {homedir, tmpdir} = require('node:os');
const {execFileSync} = require('node:child_process');
const {createHash, verify, sign, X509Certificate} = require('node:crypto');
const repo = 'quantum-osiris/horus';
const remote = 'https://github.com/' + repo + '.git';
const initial = '204209719b5ecc5dbeb84159c98b2eddd7fd2bea';
const base = 'b93c61234fb3d7b0bc8da8dd9eb115e07f021b48';
const cert = '65bff32a889dbc3b3c61bccbe33cc8066c87272586cbe48af64b5b42ccecfc4a';
const pub = "-----BEGIN PUBLIC KEY-----\nMIIBojANBgkqhkiG9w0BAQEFAAOCAY8AMIIBigKCAYEAj4NPOWQG2Fdz9Opkeh62\nrrhIpTt0CIEGrcwZouy1oW88J1yIiyxUz3q2QnKjepBgpzC0aPs+HxW6GY9Ac6uK\nFNSchnzOUu3bgYz78fL7KWzYCyB7pn+g93RIRvP+rq1cYkQ9MjrG3Q66kFTglzrr\nS7OIJuhzVAQJ1jDD0uiU4lH27zzBMDz0I0n2j7hqrdBnT+e7AjmWaJ5yZK2MjmBq\n1n0Yvkmb/QhyRXv32QHGdZJ6/6So/o4HEIf2xp5GknxCjB5R0syffwvJPBS31tiE\n3z+zgShCz/2/0AC8DphmOI712KBTtKPt/gejG5m397B55za9ScEQAhTE142AJZqi\nkk82utuB5rJmqFGn/7yjUQWejdeTewsSsvaTxm/Nb89y0J+sdTrIEUZegcmlllb7\nDFFBzqe7D2ufSPG7qJTHbdp5Qc0l1/RLUjwrdNBJpde1yKgcJfQW21rLL0cp90FT\nIXOJMTKZ8H5VLMRMm3zSTK6K4WIAJDhDNsHT5MTjK22FAgMBAAE=\n-----END PUBLIC KEY-----\n";
const root = join(homedir(), '.local', 'share');
const keyDir = process.env.HORUS_SIGNING_DIR || join(root, 'horus-android-signing');
const store = join(keyDir, 'horus.p12'), pass = join(keyDir, 'store.pass');
const sdk = process.env.ANDROID_HOME || process.env.ANDROID_SDK_ROOT ||
  [join(homedir(),'Android','Sdk'),join(homedir(),'Android','sdk'),join(homedir(),'android-sdk'),'/opt/android-sdk']
    .find(p=>fs.existsSync(join(p,'build-tools','36.0.0','apksigner'))) || join(homedir(),'Android','Sdk');
const tools = join(sdk, 'build-tools', '36.0.0');
const unit = 'horus-android-release';
const state = join(root, unit);
const apk = 'HORUS.apk', sum = apk + '.sha256';
const hash = data => createHash('sha256').update(data).digest('hex');
const check = (ok, msg) => { if (!ok) throw new Error(msg); };
const hex = s => typeof s === 'string' && /^[a-f0-9]{40}$/.test(s);
const raw = 'https://raw.githubusercontent.com/' + repo + '/';
const mirrorUrl = revision => raw + 'android-file-' + revision + '/';
function run(cmd, args, opts = {}) {
  return execFileSync(cmd, args, {timeout: 180000, maxBuffer: 16*1024*1024,
    encoding:'utf8', stdio:['ignore','pipe','inherit'], ...opts});
}
const git = (cwd, ...args) => run('git', ['-C', cwd, ...args]).trim();
const gh = (...args) => run('gh', args);
const api = path => JSON.parse(gh('api','repos/'+repo+'/'+path));
function getHead() {
  const r = api('git/ref/heads/main');
  check(r.ref === 'refs/heads/main' && r.object.type === 'commit' && hex(r.object.sha), 'Invalid main ref');
  return r.object.sha;
}
function assertHead(revision) {
  check(getHead() === revision, 'main moved. Retry on the new head.');
}
function download(url, outfile) {
  run('curl',['--proto','=https','--proto-redir','=https','--fail','-sSL','--retry','3','--max-time','150',
    '--output',outfile,url],{timeout:540000});
}
function parseNote(body) {
  const matches = [...body.matchAll(/<!-- (horus-android-v1 ([1-9][0-9]{0,9}) ([a-f0-9]{40}) ([a-f0-9]{64})) ([a-zA-Z0-9+/=]{128,1024}) -->/g)];
  check(matches.length === 1 && body.length <= 65536,'Expected one signed HORUS manifest');
  const [note,payload,version,revision,digest,sig] = matches[0];
  check(+version <= 2100000000 && verify('sha256',Buffer.from(payload),pub,Buffer.from(sig,'base64')),
    'Invalid HORUS release signature or version');
  return {note,code:+version,revision,digest};
}
function parseRelease(r) {
  const release = parseNote(r.body);
  check(r.tag_name === 'android-'+release.revision && r.target_commitish === release.revision &&
    !r.draft && !r.prerelease, 'Unexpected release target or state');
  return release;
}
function same(a,b) { return a.revision===b.revision && a.digest===b.digest && a.code===b.code; }
function highest(a,b) {
  if (a.code===b.code || a.revision===b.revision) check(same(a,b),'Conflicting release records');
  return a.code>b.code ? a:b;
}
function assetOK(r, name, digest) {
  const matches = r.assets.filter(a=>a.name===name);
  if (!matches.length) return false;
  check(matches.length===1 && matches[0].state==='uploaded' && matches[0].digest==='sha256:'+digest,
    'Conflicting release attachment: '+name+'. Refusing to replace it.');
  return true;
}
function inventory() {
  const r = api('releases/latest');
  const attached = parseRelease(r);
  check(assetOK(r,apk,attached.digest),'Latest release missing verified attachment');
  const meta = api('contents/update.txt?ref=android-downloads');
  const mirror = parseNote(Buffer.from(meta.content,'base64').toString());
  return {head:getHead(),attached,mirror,current:highest(attached,mirror)};
}
function decide(inv) {
  if (inv.head !== inv.current.revision) return 'build';
  return same(inv.attached,inv.current) ? 'current' : 'attach';
}
function signer() {
  for (const file of [store,pass]) {
    const s=fs.lstatSync(file);
    check(s.isFile() && s.uid===process.getuid() && !(s.mode & 0o077),
      'The signing files must be private regular files owned by this account.');
  }
  const pem=run('openssl',['pkcs12','-in',store,'-passin','file:'+pass,'-nokeys','-clcerts']);
  const start=pem.indexOf('-----BEGIN CERTIFICATE-----');
  check(start>=0,'No signing certificate');
  const x=new X509Certificate(pem.slice(start));
  check(hash(x.raw)===cert && x.publicKey.export({format:'pem',type:'spki'}).trim()===pub.trim(),
    'Different release signer. Keep the installed app and recover the original key.');
}
function inspect(dir,m) {
  const path=join(dir,apk);
  check(hash(fs.readFileSync(path))===m.digest,'APK digest mismatch');
  const info=run(join(tools,'apksigner'),['verify','--verbose','--print-certs',path]);
  check(info.split(/\r?\n/).includes('Signer #1 certificate SHA-256 digest: '+cert) &&
    !info.includes('Signer #2 certificate'), 'Unexpected Android certificate');
  run(join(tools,'zipalign'),['-c','-P','16','4',path]);
  const badging=run(join(tools,'aapt2'),['dump','badging',path]);
  check(badging.includes("package: name='org.horus.app' versionCode='"+m.code+"' versionName='0.3."+m.code+"'")
    && !/^application-debuggable/m.test(badging),'Wrong app or version, or debuggable APK');
  for (const name of ['keyboard_context.py','update-release.sh']) {
    const file=join(dir,name);
    download(raw+m.revision+'/android/app/src/main/assets/'+name,file);
    check(run('unzip',['-p',path,'assets/'+name],{encoding:null}).equals(fs.readFileSync(file)),
      'Packaged file differs from main: '+name);
  }
  fs.writeFileSync(join(dir,sum),m.digest+'  '+apk+'\n');
}
function signingPayload(code,revision,digest) {
  const payload='horus-android-v1 '+code+' '+revision+' '+digest;
  const key=run('openssl',['pkcs12','-in',store,'-passin','file:'+pass,'-nocerts','-nodes'],{encoding:null});
  try {
    const sig=sign('sha256',Buffer.from(payload),key).toString('base64');
    return parseNote('<!-- '+payload+' '+sig+' -->');
  } finally { key.fill(0); }
}

function jdk() {
  return process.env.JAVA_HOME || [join(homedir(),'.jdks','temurin-17'),'/usr/lib/jvm/java-17-openjdk-amd64',
    '/usr/lib/jvm/java-17-openjdk-arm64'].find(p=>fs.existsSync(join(p,'bin','javac'))) ||
    dirname(dirname(fs.realpathSync(run('which',['javac']).trim())));
}
function sandbox(src, commands) {
  // Limit project code to a clean, disposable build, with no signing directory or GH credentials.
  const args=['--die-with-parent','--new-session','--unshare-all','--share-net','--clearenv',
    '--ro-bind','/usr','/usr','--proc','/proc','--dev','/dev','--tmpfs','/tmp','--dir','/home/build',
    '--ro-bind',fs.realpathSync(sdk),'/sdk','--ro-bind',fs.realpathSync(jdk()),'/jdk',
    '--bind',src,'/src','--chdir','/src','--setenv','HOME','/home/build',
    '--setenv','PATH','/jdk/bin:/usr/local/bin:/usr/bin:/bin','--setenv','ANDROID_HOME','/sdk',
    '--setenv','JAVA_HOME','/jdk','--setenv','JAVA_TOOL_OPTIONS','-Duser.home=/home/build',
    '--setenv','ANDROID_USER_HOME','/home/build/.android','--setenv','LANG','C.UTF-8','--setenv','GRADLE_USER_HOME','/home/build/.gradle'];
  for (const p of ['/bin','/sbin','/lib','/lib64','/etc/alternatives','/etc/java-17-openjdk','/etc/ssl/certs',
      '/etc/resolv.conf','/etc/hosts','/etc/nsswitch.conf','/etc/passwd','/etc/group','/etc/ld.so.cache'])
    if(fs.existsSync(p)) args.push('--ro-bind',fs.realpathSync(p),p);
  args.push('/bin/bash','-euc',[
    'test -w "$HOME" && test -w /src || exit 1',
    'test -r /sdk/platforms/android-37/android.jar',
    'test -x /sdk/build-tools/36.0.0/aapt2',
    'mkdir -p "$GRADLE_USER_HOME" "$ANDROID_USER_HOME"',
    'javac -version',
    'git --version',
    'python3 -c "import sys; assert sys.version_info >= (3,12)"',
    'python3 -m venv /tmp/venv',
    '/tmp/venv/bin/python -m pip --version',
    ...commands
  ].join('\n'));
  run('bwrap',args,{timeout:3600000,stdio:'inherit',env:{PATH:'/usr/bin:/bin'}});
}
function build(dir,inv) {
  signer();
  const src=join(dir,'source');
  run('git',['clone','--quiet','--no-tags','--single-branch','-b','main',remote,src],
    {timeout:600000});
  const revision=git(src,'rev-parse','HEAD');
  check(revision===inv.head,'main changed during checkout');
  for (const ancestor of [base,inv.current.revision,inv.attached.revision,inv.mirror.revision])
    git(src,'merge-base','--is-ancestor',ancestor,revision);
  const code=Number(git(src,'rev-list','--count','HEAD'));
  check(Number.isSafeInteger(code) && code>inv.current.code && code<=2100000000,'Version did not advance');
  const source = path => git(src,'show','HEAD:android/'+path);
  check(source('horus-release.pub')===pub.trim(),'Update public key changed');
  const kotlin='app/src/main/kotlin/org/';
  for (const [file,line] of [
    ['horus/app/HorusPreferences.kt','const val PREFS_NAME = "horus"'],
    ['osiris/android/ime/prefs/ImePreferences.kt','const val IME_PREFS_NAME = "osiris_nexus_ime_prefs_v2"']
  ]) check(source(kotlin+file).includes(line),'Settings store changed. Review migration before release.');
  check(source('app/src/main/AndroidManifest.xml').includes('org.osiris.android.ime.OsirisSmartKeyboardService'),
    'Keyboard service identity changed');
  sandbox(src,[
    '/tmp/venv/bin/python -m pip install -q pytest==8.4.2',
    '/tmp/venv/bin/python -m pytest -o addopts="" --noconftest -p no:cacheprovider -q tests/test_github_android_release.py tests/test_termux_cli_update.py',
    'cd android',
    'common=(--no-daemon --max-workers=3 --console=plain -Dorg.gradle.jvmargs=-Xmx4g -Phorus.envFile=/dev/null)',
    './gradlew "${common[@]}" :app:testDebugUnitTest :keyboard:testDebugUnitTest',
    './gradlew "${common[@]}" -Phorus.releaseCode='+code+' :app:assembleRelease',
    'test "$(git rev-parse HEAD)" = '+revision,
    'test -z "$(git status --porcelain --untracked-files=no)"'
  ]);
  const product = path => {
    const file=join(src,'android/app/build',path);
    check(fs.realpathSync(file)===file && fs.statSync(file).isFile(),'Invalid build output path');
    return file;
  };
  const config=fs.readFileSync(product('generated/source/buildConfig/release/org/horus/app/BuildConfig.java'),'utf8');
  for (const [key,val] of Object.entries({REVISION:revision,RELEASE_KEY:pub.split('-----')[2].replace(/\s/g,''),
      GEMINI_KEY:'',MISTRAL_KEY:'',WORKER_TOKEN:''}))
    check(config.includes('HORUS_'+key+' = "'+val+'";'),'Unexpected release config: '+key);
  const unsigned=product('outputs/apk/release/app-release-unsigned.apk');
  assertHead(revision);
  const file=join(dir,apk);
  run(join(tools,'apksigner'),['sign','--ks',store,'--ks-key-alias','horus','--ks-pass','file:'+pass,'--out',file,unsigned]);
  const digest=hash(fs.readFileSync(file));
  inspect(dir,{revision,code,digest});
  const signed=signingPayload(code,revision,digest);
  fs.writeFileSync(join(dir,'update.txt'),signed.note+'\n');
  return signed;
}
function publishMirror(dir,m,previous) {
  check(fs.statSync(join(dir,apk)).size<104857600,'Over GitHub file limit. Use reviewed attachment publication.');
  const name='android-downloads', tag='android-file-'+m.revision;
  const d=join(dir,'mirror');
  fs.mkdirSync(d);
  const g=(...args)=>git(d,'-c','credential.helper=','-c','credential.helper=!gh auth git-credential',
    '-c','user.name=HORUS release','-c','user.email=354534380+quantum-osiris@users.noreply.github.com',...args);
  g('init','-q','-b',name);
  g('fetch','--no-tags','--depth=1',remote,'refs/heads/'+name);
  const tip=g('rev-parse','FETCH_HEAD');
  check(same(parseNote(g('show',tip+':update.txt')),previous) && m.code>previous.code,
    'Newer mirror detected. Check release history.');
  g('update-ref','refs/heads/'+name,tip);
  for (const file of [apk,sum,'update.txt']) fs.copyFileSync(join(dir,file),join(d,file));
  g('add','-f','--',apk,sum,'update.txt');
  g('commit','-q','-m','Signed HORUS 0.3.'+m.code+' from '+m.revision);
  assertHead(m.revision);
  g('push','--atomic',remote,'HEAD:refs/heads/'+name,'HEAD:refs/tags/'+tag);
}
function mirrorFile(dir,m) {
  const baseURL=mirrorUrl(m.revision);
  download(baseURL+'update.txt',join(dir,'public-note'));
  check(same(parseNote(fs.readFileSync(join(dir,'public-note'),'utf8')),m),'Signed tag mismatch');
  download(baseURL+apk,join(dir,apk));
  inspect(dir,m);
}
function attach(dir,m) {
  const tag='android-'+m.revision;
  assertHead(m.revision);
  const releases=api('releases?per_page=100');
  if (!releases.some(r=>r.tag_name===tag)) {
    const body='[Download HORUS.apk]('+mirrorUrl(m.revision)+apk+') for Android 13 or newer.\n\n'+
      'Update both pairs the app and Termux CLI at this commit. Confirm the Android update. '+
      'After a manual APK install, choose Workstation Setup > App updates > Install or sync Termux CLI. '+
      'Keep your current installation if the signing keys differ. [Installation notes](https://github.com/'+repo+
      '/blob/'+m.revision+'/android/README.md).\n\nAPK SHA-256: '+m.digest+'\n\n'+m.note+'\n';
    const notes=join(dir,'notes.md');
    fs.writeFileSync(notes,body);
    gh('release','create',tag,'--repo',repo,'--target',m.revision,'--latest=false',
      '--title','HORUS Android 0.3.'+m.code,'--notes-file',notes);
  }
  const refresh = () => {
    const r=api('releases/tags/'+tag);
    check(same(m,parseRelease(r)) && api('git/ref/tags/'+tag).object.sha===m.revision,
      'Tag or release changed. No replacements allowed.');
    return r;
  };
  let release=refresh();
  // Reject conflicting files before uploading either asset.
  assetOK(release,apk,m.digest);
  assetOK(release,sum,hash(fs.readFileSync(join(dir,sum))));
  for (const name of [sum,apk]) {
    const file=join(dir,name);
    const digest=hash(fs.readFileSync(file));
    if (!assetOK(release,name,digest)) {
      assertHead(m.revision);
      run('gh',['release','upload',tag,file,'--repo',repo],{timeout:600000});
      release=refresh();
      check(assetOK(release,name,digest),'Upload incomplete');
    }
  }
  const remoteFile=join(dir,'attached.apk');
  download('https://github.com/'+repo+'/releases/download/'+tag+'/'+apk,remoteFile);
  check(hash(fs.readFileSync(remoteFile))===m.digest,'Downloaded attachment mismatch');
  const final=inventory();
  check(final.head===m.revision && same(final.current,m),'A new version arrived during publication');
  if (!same(final.attached,m)) gh('release','edit',tag,'--repo',repo,'--latest');
  check(same(inventory().attached,m),'Latest has not yet propagated');
}

function execute(inv, dir, mode, io) {
  const action=decide(inv);
  if (action==='current') return 'current';
  let m=inv.current;
  if (action==='build') {
    check(mode==='--once','No existing mirror for this main. A signed build is required.');
    m=io.build(dir,inv);
    check(m.revision===inv.head && m.code>inv.current.code,'Stale build');
    io.publishMirror(dir,m,inv.mirror);
  }
  io.mirrorFile(dir,m);
  io.attach(dir,m);
  return action==='build' ? 'published' : 'attached';
}
function once(mode) {
  const inv=inventory();
  console.log('main',inv.head,'mirror',inv.mirror.code,'attached',inv.attached.code,'action',decide(inv));
  if (mode==='--check') return;
  const dir=fs.mkdtempSync(join(tmpdir(),'horus-publish-'));
  try { console.log(execute(inv,dir,mode,{build,publishMirror,mirrorFile,attach})); }
  finally { fs.rmSync(dir,{recursive:true,force:true}); }
}
function install() {
  check(process.platform==='linux' && process.getuid()!==0,'Use your personal Linux signing account');
  signer();
  check(Number(process.versions.node.split('.')[0])>=18,'Node 18+ required');
  for (const exe of ['bwrap','curl','flock','gh','git','openssl','unzip','systemctl','python3'])
    run('which',[exe]);
  for (const exe of ['apksigner','aapt2','zipalign']) fs.accessSync(join(tools,exe),fs.constants.X_OK);
  fs.accessSync(join(sdk,'platforms','android-37','android.jar'));
  const java=jdk();
  check(run(join(java,'bin','javac'),['-version']).trim().startsWith('javac 17.'),'Set JAVA_HOME to JDK 17');
  const probe=fs.mkdtempSync(join(tmpdir(),'horus-sandbox-check-'));
  try { sandbox(probe,[]); }
  finally { fs.rmSync(probe,{recursive:true,force:true}); }
  run('systemctl',['--user','show','--property=Version'],{stdio:'ignore'});
  const bin=join(state,'publisher.cjs');
  const units=join(homedir(),'.config','systemd','user');
  const paths=[process.execPath,bin,keyDir,sdk,java];
  check(paths.every(p=>/^\/[a-zA-Z0-9._/+-]+$/.test(p)),'Use absolute paths without shell metacharacters or spaces');
  const sysPath=[dirname(process.execPath),join(java,'bin'),join(homedir(),'.local','bin'),'/usr/local/bin','/usr/bin','/bin'].join(delimiter);
  // Exercise the same executable search path as the timer, without shell-only access tokens.
  const env={...process.env,PATH:sysPath};
  for (const name of ['GH_TOKEN','GITHUB_TOKEN','GH_CONFIG_DIR','XDG_CONFIG_HOME']) delete env[name];
  for (const exe of ['bwrap','curl','flock','gh','git','openssl','unzip']) run('which',[exe],{env});
  run('gh',['auth','status','--hostname','github.com'],{env,stdio:'ignore'});
  const service=[
    '[Unit]','Description=HORUS verified Android publisher','After=network-online.target',
    '[Service]','Type=oneshot','UMask=0077','TimeoutStartSec=100min',
    'Environment=PATH='+sysPath,'Environment=JAVA_HOME='+java,'Environment=ANDROID_HOME='+sdk,
    'Environment=HORUS_SIGNING_DIR='+keyDir,'ExecStart='+process.execPath+' '+bin+' --once',''
  ].join('\n');
  const timer=['[Unit]','Description=Publish new HORUS main revisions',
    '[Timer]','OnStartupSec=1min','OnUnitInactiveSec=15min','AccuracySec=30s',
    '[Install]','WantedBy=timers.target',''].join('\n');
  fs.mkdirSync(units,{recursive:true,mode:0o700});
  fs.mkdirSync(state,{recursive:true,mode:0o700});
  const files=[[bin,fs.readFileSync(__filename,'utf8')],[join(units,unit+'.service'),service],[join(units,unit+'.timer'),timer]];
  for (const [path,body] of files) {
    if (fs.existsSync(path)) check(fs.lstatSync(path).isFile() && fs.readFileSync(path,'utf8')===body,
      'Existing local file differs. Review before replacing: '+path);
  }
  for (const [path,body] of files) if (!fs.existsSync(path)) fs.writeFileSync(path,body,{mode:0o600,flag:'wx'});
  run('systemctl',['--user','daemon-reload']);
  run('systemctl',['--user','enable','--now',unit+'.timer']);
  run('systemctl',['--user','is-active',unit+'.timer']);
  console.log('Timer enabled. Running first check now.');
  run('systemctl',['--user','start',unit+'.service'],{stdio:'inherit',timeout:6100000});
  run('journalctl',['--user','-u',unit+'.service','-n','12','--no-pager'],{stdio:'inherit'});
}
function selfTest() {
  const old=parseNote('<!-- horus-android-v1 282 204209719b5ecc5dbeb84159c98b2eddd7fd2bea 0ffd2f23d82cf0c9374b7e334a6161c9974cbe2a957a5f5f243d5fc06ec8fdb0 UeT3cJlBnxRmswIrGdW8L2s6L2OKo9SHRAMnQvpa08wp5Vcl/rpzqwCC2FMTpo/Awa0S/Vvx3dMcjVavUcV7Fi6FOT8VJ9tC9n8nQBF9xy7F9f/hRHYbjx+2aFnWLtgQ/3o+gjJnLN9p/d37XXPZfpK46JY6hYFrue5u7VoEa6QttKkXIuioCTY7h2wh6zOwKs/h8K5KP5gvCQQ10eASzgqyl06bWAxbhOxmw5TGT/8kUy9JrKXYnV09j12vS9//5BIo9rrYuFC/HffAKFOeMDhPvwZjpwOObPp2Pk9I1AnRXovHBmLNqHiqWl6Am8+14Ii1Qez+xGywYBBJvRWu0uy4f7AX3Ii9DtKMn8/+XjfHZoyYVfnS40oBO5AkdyFPW3NWoD7YCjgM7Lj+J196oPVIY/6etufAcbQg6oHhUKdl5obnOzUjvxCWQvrxDvIIAjOGkDoGUkquvgczXbOYmcow16KE54btvj6cZHUzZpS3bShaAxf+EPjwf4ZeIlQC -->');
  const newer=parseNote('<!-- horus-android-v1 305 b93c61234fb3d7b0bc8da8dd9eb115e07f021b48 066e104f7d316c4cf43e4d8eb9efea32f6ff102f0e853bf84f70fd5aac1f5427 DyIoSMh0PEds7mdG+Hpr2EbOpW+Xpbyd5RzVD9hFJNi569I6Vw/bg0QKO6CHyK3TpVzDiTpVxwbetNIfh9fcpLXZLd7bniTC2YAK3GH7qiEmi/TbL8/SDk/kNoY4ZMHoz1JUQcxmHSZ3x0HueyOUWu5bGykqY4qaj02e0TEY40qgztHHkTA4g5QjNdPHidLS2KDqpb/vXCCMn2Yf3vcl4tpxjthdjCMHYx9vN+DWHXz3oVJD1ZJj4E8ylB2U3jQRoU5KiCYdNgCQPU/AAk7aJe0K4yRa5mmUbfco4Z75YW9xbhhgd0AgbFgDm+N2zdqQyvqOXgtnwVGc+XCWPBPjUDgunWGpxdNlacvVtJ6sEbwhOVHuCggEe3sckUQZmKBIL0PYm/2/KVX1TmXUKurYgjP9NpMa19DSKnjavJqXnKGkpKcaXvpdi2akCPM71sqAemKCCxxXFqOcngwhZwWCoWWCibP7xsnvaoCpMp4Ncd2YHPGZdeYOfBFuRtcFdwux -->');
  check(old.revision===initial && newer.revision===base && newer.code===305,'Reference verification failed');
  let count=0;
  function test(ok){check(ok,'Test '+(count+1)+' failed');count++;}
  function rejects(f){try { f(); } catch { test(true); return; } test(false);}
  rejects(()=>parseNote(newer.note.replace(' 305 ',' 306 ')));
  rejects(()=>parseNote(old.note+newer.note));
  rejects(()=>highest(newer,{...newer,digest:'0'.repeat(64)}));
  rejects(()=>highest(newer,{...newer,revision:initial}));
  rejects(()=>parseRelease({body:newer.note,target_commitish:base,tag_name:'android-'+initial}));
  test(same(highest(old,newer),newer));
  const asset={name:apk,state:'uploaded',digest:'sha256:'+newer.digest};
  test(assetOK({assets:[asset]},apk,newer.digest));
  rejects(()=>assetOK({assets:[asset,asset]},apk,newer.digest));
  rejects(()=>assetOK({assets:[asset]},apk,old.digest));
  test(!assetOK({assets:[]},apk,old.digest));
  const inv={head:base,attached:old,current:newer,mirror:newer};
  const next={revision:'f'.repeat(40),code:306};
  const calls=[];
  const io={build:()=>{calls.push('build');return next},publishMirror:()=>calls.push('mirror'),
    mirrorFile:()=>calls.push('verify'),attach:()=>calls.push('attach')};
  test(execute({...inv,attached:newer},'', '--once',io)==='current' && calls.length===0);
  test(execute(inv,'','--promote',io)==='attached' && calls.join()==='verify,attach');
  const changed={...inv,head:next.revision};
  calls.length=0;
  rejects(()=>execute(changed,'','--promote',io));
  test(calls.length===0);
  test(execute(changed,'','--once',io)==='published' && calls.join()==='build,mirror,verify,attach');
  calls.length=0;
  rejects(()=>execute(changed,'','--once',{...io,build:()=>newer}));
  rejects(()=>execute(inv,'','--once',{...io,mirrorFile:()=>{throw new Error('bad bytes')}}));
  test(calls.length===0);
  console.log(count,'offline checks passed');
}
function main() {
  process.umask(0o077);
  process.env.GH_HOST='github.com';
  process.env.GH_PROMPT_DISABLED='1';
  process.env.GIT_TERMINAL_PROMPT='0';
  const mode=process.argv[2] || '--check';
  if (mode==='--self-test') return selfTest();
  if (mode==='--install') { selfTest(); return install(); }
  if (mode==='--check') return once(mode);
  check(['--once','--promote'].includes(mode),'Use --check, --self-test, --promote, --once or --install');
  if (process.argv[3]==='locked') return once(mode);
  fs.mkdirSync(state,{recursive:true,mode:0o700});
  run('flock',['-n',join(state,'publish.lock'),process.execPath,__filename,mode,'locked'],
      {stdio:'inherit',timeout:5900000});
}
if (require.main===module) {
  try { main(); }
  catch (error) { console.error('Release stopped:',error.message); process.exitCode=1; }
}
