"use strict";var po=Object.create;var tt=Object.defineProperty;var fo=Object.getOwnPropertyDescriptor;var mo=Object.getOwnPropertyNames;var ho=Object.getPrototypeOf,go=Object.prototype.hasOwnProperty;var bo=(t,e)=>{for(var n in e)tt(t,n,{get:e[n],enumerable:!0})},gn=(t,e,n,s)=>{if(e&&typeof e=="object"||typeof e=="function")for(let r of mo(e))!go.call(t,r)&&r!==n&&tt(t,r,{get:()=>e[r],enumerable:!(s=fo(e,r))||s.enumerable});return t};var Y=(t,e,n)=>(n=t!=null?po(ho(t)):{},gn(e||!t||!t.__esModule?tt(n,"default",{value:t,enumerable:!0}):n,t)),yo=t=>gn(tt({},"__esModule",{value:!0}),t);var Go={};bo(Go,{activate:()=>Jo,deactivate:()=>Wo});module.exports=yo(Go);var Xn=Y(require("node:child_process")),Qn=Y(require("node:crypto")),me=Y(require("node:fs")),F=Y(require("node:path")),Ut=require("node:string_decoder"),c=Y(require("vscode"));var En=Y(require("node:crypto")),Oe=Y(require("node:fs")),Nn=Y(require("node:net"));var rt=Y(require("node:child_process")),X=Y(require("node:fs")),st=Y(require("node:path")),vo=["YSCB_CALLER_MODE","ANTIGRAVITY_AGENT","ANTIGRAVITY_CONVERSATION_ID","ANTIGRAVITY_TRAJECTORY_ID","ANTIGRAVITY_SESSION","AGY_AGENT","AGY_SESSION","CLAUDECODE","CLAUDE_CODE_ENTRYPOINT","CLAUDE_CODE_SESSION_ID","CLAUDE_CODE_SSE_PORT","CODEX_SANDBOX","CODEX_THREAD_ID","CODEX_CI","GEMINI_CLI","CURSOR_AGENT","OPENCODE","AIDER_SESSION","WINDSURF_AGENT"],wo=["CI","GITHUB_ACTIONS","GITLAB_CI","TF_BUILD","BUILDKITE","CIRCLECI","TRAVIS","JENKINS_URL","BITBUCKET_BUILD_NUMBER"],yn=new Set([...vo,...wo]);function ie(t=process.platform){return t==="win32"?st.win32:st.posix}function ke(t,e=process.platform){let s=ie(e).resolve(t);return e==="win32"?s.replace(/[.\s]+$/,"").toLowerCase():s}function ye(t,e,n=process.platform){let s=ie(n),r=s.relative(ke(t,n),ke(e,n));return r===""||!r.startsWith("..")&&!s.isAbsolute(r)}function bn(t,e){let n=e.platform??process.platform,s=ie(n),r=ke(t,n),a=s.join(e.realYscbRoot,"config.local");if(ye(a,r,n))return!0;let l=ke(s.join(e.realHostDir,"yscb.config.local.json"),n);if(r===l)return!0;let d=ke(s.join(e.realYscbRoot,".cache","daemon","daemon.json"),n);if(r===d)return!0;let p=r.replace(/\\/g,"/").toLowerCase(),m=p.slice(p.lastIndexOf("/")+1);return!!(p.endsWith("/.git/config")||p===".git/config"||m===".env"||m.startsWith(".env.")||m.endsWith(".pem")||m.endsWith(".key")||m.endsWith(".p12"))}function xo(t,e,n){let s=ie(n),r=[],a=s.resolve(t);for(;;)try{if(X.lstatSync(a).isSymbolicLink()){let m;try{m=X.realpathSync.native(a)}catch{throw new Error("ACCESS_DENIED: dangling symlink rejected.")}if(!e.some(g=>ye(g,m,n)))throw new Error("ACCESS_DENIED: symlink target escapes allowed workspace roots.");a=m}let d=X.realpathSync.native(a);if(!e.some(m=>ye(m,d,n)))throw new Error("ACCESS_DENIED: resolved path escapes allowed workspace roots.");return r.length===0?{realPath:d,exists:!0}:{realPath:s.join(d,...r.reverse()),exists:!1}}catch(l){let d=l?.code;if(d==="ENOENT"){let p=s.dirname(a);if(p===a)throw new Error("ACCESS_DENIED: unable to resolve workspace path root.");r.push(s.basename(a)),a=p;continue}throw l instanceof Error&&l.message.startsWith("ACCESS_DENIED")?l:new Error(`ACCESS_DENIED: failed to stat path (${d??"error"}).`)}}function ae(t,e){let n=e.platform??process.platform,s=ie(n);if(typeof t!="string")throw new Error("ACCESS_DENIED: URI must be a string.");let r=t.indexOf("://");if(r<=0)throw new Error(`ACCESS_DENIED: malformed SemanticUri '${t}'.`);let a=t.slice(0,r),l=t.slice(r+3);if(l.startsWith("@/")||l==="@")throw new Error(`ACCESS_DENIED: unbound module placeholder in URI '${t}'.`);if(/[\x00-\x1f\x7f]/.test(l)||l.includes("\\")||l.includes(":")||l.startsWith("/"))throw new Error(`ACCESS_DENIED: forbidden character or prefix in URI '${t}'.`);let d=l===""?[]:l.split("/");for(let R of d){if(R===""||R==="."||R==="..")throw new Error(`ACCESS_DENIED: forbidden path segment in URI '${t}'.`);if(n==="win32"&&/[.\s]$/.test(R))throw new Error(`ACCESS_DENIED: trailing dot or space in Windows URI segment '${R}'.`)}let p=Object.prototype.hasOwnProperty.call(e.uriMounts,a)?e.uriMounts[a]:void 0;if(typeof p!="string")throw new Error(`ACCESS_DENIED: URI scheme '${a}://' is not exported in uri_mounts.`);let m=[e.realProjectRoot,e.realHostDir,e.realYscbRoot],g=s.resolve(e.realProjectRoot,p),v=xo(g,m,n),y=v.realPath,w=y,I=v.exists;for(let R=0;R<d.length;R+=1){let B=d[R],j=s.join(w,B);if(!I){w=j;continue}try{if(X.lstatSync(j).isSymbolicLink()){let C=X.realpathSync.native(j);if(!ye(y,C,n)||!m.some(H=>ye(H,C,n)))throw new Error(`ACCESS_DENIED: symlink '${B}' escapes mount boundary.`);w=C}else w=n==="linux"?j:X.realpathSync.native(j)}catch(x){let C=x?.code;if(C==="ENOENT"){let H=!1;try{X.lstatSync(j).isSymbolicLink()&&(H=!0)}catch{H=!1}if(H)throw new Error(`ACCESS_DENIED: dangling symlink '${B}' rejected.`);I=!1,w=j;continue}throw x instanceof Error&&x.message.startsWith("ACCESS_DENIED")?x:new Error(`ACCESS_DENIED: path verification failed (${C??"error"}).`)}}let _=d.length>0?s.join(y,...d):y;if(!ye(y,w,n)||!m.some(R=>ye(R,w,n))||bn(_,e)||bn(w,e))throw new Error(`ACCESS_DENIED: target '${t}' violates workspace boundary or secret denylist.`);return{realPath:w,exists:I,relPath:l}}function vn(t,e){let n=t.toUpperCase();return yn.has(n)?!0:e.some(s=>s.length>0&&n.startsWith(s))}function Tt(t=process.env,e=[]){let n=e.map(r=>r.toUpperCase()).filter(Boolean),s={...t};for(let r of Object.keys(s))vn(r,n)&&delete s[r];return s}function wn(t=process.env,e={},n=[]){let s=n.map(l=>l.toUpperCase()).filter(Boolean),r={};for(let l of yn)r[l]=null;for(let l of[...Object.keys(t),...Object.keys(e)])vn(l,s)&&(r[l]=null),l.toUpperCase()==="TERM"&&l!=="TERM"&&(r[l]=null);let a=t.TERM;return r.TERM=!a||a.trim().toLowerCase()==="dumb"?"xterm-256color":a,r}var nt=class{cached=null;cacheKey="";invalidate(){this.cached=null,this.cacheKey=""}resolve(e,n,s="",r=process.platform,a=ko){let l=`${r}|${e}|${n}|${s}`;if(this.cached&&this.cacheKey===l)return this.cached;let d=ie(r),p=[];n&&d.isAbsolute(n)&&p.push({executable:n,launcherFlags:[]});let m=r==="win32"?d.join(e,".venv","Scripts","python.exe"):d.join(e,".venv","bin","python");p.push({executable:m,launcherFlags:[]}),s&&s.trim()&&p.push({executable:s.trim(),launcherFlags:[]}),r==="win32"?(p.push({executable:"python.exe",launcherFlags:[]}),p.push({executable:"py.exe",launcherFlags:["-3"]})):(p.push({executable:"python3",launcherFlags:[]}),p.push({executable:"python",launcherFlags:[]}));for(let g of p)if(a(g.executable,g.launcherFlags))return this.cached=g,this.cacheKey=l,g;throw new Error("No executable Python 3.11+ interpreter found for current OS/container.")}};function ko(t,e){try{return rt.execFileSync(t,[...e,"-c","import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"],{shell:!1,windowsHide:!0,timeout:1500,stdio:"ignore"}),!0}catch{return!1}}function it(t,e={},n){let s;if(Array.isArray(n?.cli_command_path)&&n.cli_command_path.length>0)s=n.cli_command_path.map(a=>String(a));else{let a=t.split(".").filter(Boolean);s=a[0]==="core"&&a.length>1?a.slice(1):a}let r=new Set;if(Array.isArray(n?.cli_positional_fields)){for(let a of n.cli_positional_fields)if(Object.prototype.hasOwnProperty.call(e,a)){let l=e[a];if(Array.isArray(l)){for(let d of l)d!=null&&s.push(typeof d=="string"?d:JSON.stringify(d));r.add(a)}else l!=null&&(s.push(typeof l=="string"?l:JSON.stringify(l)),r.add(a))}}for(let[a,l]of Object.entries(e)){if(r.has(a))continue;let d=`--${a.replace(/_/g,"-")}`;typeof l=="boolean"?l&&s.push(d):l!=null&&s.push(d,typeof l=="string"?l:JSON.stringify(l))}return s}function So(t,e=!1){if(e)throw new Error("SECURITY_BLOCKED: secret values are strictly forbidden in CLI argv.");for(let n of t)if(typeof n!="string"||n.includes("\0"))throw new Error("SECURITY_BLOCKED: CLI argument contains forbidden NUL byte.")}async function xn(t){So(t.argv,t.isSecret===!0);let e=[...t.launcherFlags,t.realYscbEntryPath,...t.argv];return new Promise((n,s)=>{rt.execFile(t.pythonExe,e,{cwd:t.realHostDir,shell:!1,windowsHide:!0,env:Tt(process.env,t.agentEnvPrefixes),timeout:t.timeoutMs??15e3,maxBuffer:4*1024*1024},(r,a,l)=>{if(r){let d=new Error(`Headless yscb invocation failed (code=${String(r.code??"err")}).`);s(d);return}n({stdout:String(a),stderr:String(l)})})})}var _o=/^[a-z][a-z0-9_-]{0,63}$/,ot=class{constructor(e,n=process.platform){this.platform=n;this.modulesRoot=ie(n).join(e,".modules")}modulesRoot;cache=new Map;invalidate(){this.cache.clear()}lookup(e){let n=e.indexOf(".");if(n<=0)return;let s=e.slice(0,n);return _o.test(s)?this.loadModuleTasks(s)?.get(e):void 0}loadModuleTasks(e){let s=ie(this.platform).join(this.modulesRoot,e,"tasks.index.json");try{let r=X.lstatSync(s);if(!r.isFile()||r.isSymbolicLink())return null;let a=X.realpathSync.native(this.modulesRoot),l=X.realpathSync.native(s);if(!ye(a,l,this.platform))return null;let d=this.cache.get(e);if(d&&d.mtimeMs===r.mtimeMs&&d.size===r.size)return d.tasks;let p=JSON.parse(X.readFileSync(l,"utf8")),m=Array.isArray(p?.tasks)?p.tasks:[],g=new Map;for(let v of m){if(!v||typeof v!="object"||Array.isArray(v))continue;let y=v,w=typeof y.task_id=="string"?y.task_id:"";if(!w)continue;let I={};if(Array.isArray(y.command_path)&&y.command_path.length>0&&y.command_path.every(_=>typeof _=="string"&&_.length>0)&&(I.cli_command_path=e==="core"?[...y.command_path]:[e,...y.command_path]),Array.isArray(y.args)){let _=[];for(let R of y.args)if(R&&typeof R=="object"&&!Array.isArray(R)){let B=R.field;typeof B=="string"&&B.length>0&&_.push(B)}_.length>0&&(I.cli_positional_fields=_)}g.set(w,I)}return this.cache.set(e,{mtimeMs:r.mtimeMs,size:r.size,tasks:g}),g}catch{return null}}};function kn(t,e,n=process.platform){let s=t.replace(/\\/g,"/"),r=/(?:^|\/)\.cache\/(.+)$/.exec(s);if(!r)return null;let a=r[1].split("/");if(a.length===0)return null;for(let m of a)if(!m||m==="."||m===".."||m.includes(":")||/[\x00-\x1f\x7f]/.test(m))return null;let l=ie(n),d=l.join(e,".cache"),p=0;for(;p<a.length-1&&!/[*?[\]{}]/.test(a[p]);)p+=1;if(p>0){let m=l.join(d,...a.slice(0,p));if(!ye(d,m,n))return null;try{let g=X.lstatSync(m);if(g.isDirectory()&&!g.isSymbolicLink())return{baseDir:m,pattern:a.slice(p).join("/")}}catch{}}return{baseDir:d,pattern:a.join("/")}}var Sn=2,At=64*1024*1024,Co=2e3,_n=[250,600,1200];function Dt(t){let e={kind:t.kind,stream_id:t.stream_id,payload:t.payload};t.meta&&Object.keys(t.meta).length>0&&(e.meta=t.meta);let n=Buffer.from(JSON.stringify(e),"utf8");if(n.length>At)throw new Error(`RPC frame exceeds ${At} bytes.`);let s=Buffer.allocUnsafe(4);return s.writeUInt32BE(n.length,0),Buffer.concat([s,n])}function Eo(t,e,n=process.platform){let s=ie(n);if(typeof t!="string"||!s.isAbsolute(t))return!1;try{let r=Oe.realpathSync.native(t);return ke(r,n)===ke(e,n)}catch{return!1}}function Cn(t,e,n=process.platform){try{let s=Oe.readFileSync(t,"utf8"),r=JSON.parse(s);return typeof r.pid!="number"||typeof r.host!="string"||typeof r.port!="number"||!Number.isInteger(r.port)||r.port<1||r.port>65535||typeof r.boot_id!="string"||typeof r.auth_token!="string"||typeof r.workspace_root!="string"||!Eo(r.workspace_root,e,n)?null:r}catch{return null}}var at=class{constructor(e,n,s,r=()=>{},a=process.platform){this.endpointPath=e;this.realYscbRoot=n;this.realHostDir=s;this.logFn=r;this.platform=a}state="SLEEPING";connectionEpoch=0;socket=null;currentBootId=null;currentPort=null;staleBootId=null;staleEndpointMtimeMs=null;bootRetryBootId=null;bootRetryCount=0;retryTimer=null;nextStreamId=1;recvBuffer=Buffer.alloc(0);pendingControls=new Map;pendingCalls=new Map;onlineWaiters=[];stateListeners=[];getState(){return this.state}getEpoch(){return this.connectionEpoch}onStateChange(e){return this.stateListeners.push(e),()=>{this.stateListeners=this.stateListeners.filter(n=>n!==e)}}setState(e){if(this.state!==e){if(this.state=e,e==="ONLINE"){let n=this.onlineWaiters.splice(0);for(let s of n)clearTimeout(s.timer),s.resolve()}for(let n of this.stateListeners)try{n(e)}catch{}}}rejectAllPending(e){for(let[n,s]of this.pendingControls.entries())clearTimeout(s.timer),this.pendingControls.delete(n),s.reject(new Error(e));for(let[n,s]of this.pendingCalls.entries())clearTimeout(s.timer),this.pendingCalls.delete(n),s.reject(new Error(`${e} (task=${s.taskId}, stream=${n})`));if(this.state==="STOPPING"){let n=this.onlineWaiters.splice(0);for(let s of n)clearTimeout(s.timer),s.reject(new Error(e))}}allocateStreamId(){let e=0;for(;this.pendingCalls.has(this.nextStreamId)||this.nextStreamId>2147483645;)if(this.nextStreamId=this.nextStreamId>=2147483645?1:this.nextStreamId+2,e+=1,e>1e5)throw new Error("RPC stream_id space exhausted.");let n=this.nextStreamId;return this.nextStreamId=n>=2147483645?1:n+2,n}clearRetryTimer(){this.retryTimer!==null&&(clearTimeout(this.retryTimer),this.retryTimer=null)}readEndpointMtimeMs(){try{return Oe.statSync(this.endpointPath).mtimeMs}catch{return null}}tryConnectFromDisk(e=!1){if(this.state==="STOPPING")return;e&&(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0);let n=Cn(this.endpointPath,this.realYscbRoot,this.platform);if(!n){if(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.state==="SLEEPING")return;this.disconnectToSleeping("DAEMON_GONE");return}if(!e&&this.staleBootId!==null&&n.boot_id===this.staleBootId){let s=this.readEndpointMtimeMs();if(s===null||s===this.staleEndpointMtimeMs)return;this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0}(this.state==="ONLINE"||this.state==="CONNECTING")&&this.currentBootId===n.boot_id||(this.bootRetryBootId!==n.boot_id&&(this.bootRetryBootId=n.boot_id,this.bootRetryCount=0),this.connectEndpoint(n))}connectEndpoint(e){let n=this.currentBootId;this.connectionEpoch+=1;let s=this.connectionEpoch;if(this.socket){let d=this.socket;this.socket=null,d.removeAllListeners(),d.destroy()}this.recvBuffer=Buffer.alloc(0),n!==null&&n!==e.boot_id?this.rejectAllPending("DAEMON_RESTARTED"):this.rejectAllPending("RPC_RECONNECTING"),this.currentBootId=e.boot_id,this.currentPort=e.port,this.staleBootId=null,this.setState("CONNECTING");let r=Nn.createConnection({host:e.host,port:e.port});r.setNoDelay(!0),this.socket=r;let a=setTimeout(()=>{s!==this.connectionEpoch||this.state!=="CONNECTING"||(this.logFn(`RPC handshake timeout (boot=${e.boot_id.slice(0,8)}).`),this.staleBootId=e.boot_id,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.disconnectToSleeping("HANDSHAKE_TIMEOUT"))},Co),l=d=>{if(clearTimeout(a),s!==this.connectionEpoch)return;let p=this.currentBootId,m=this.currentPort;this.socket===r&&(this.socket=null),r.removeAllListeners(),r.destroy(),this.recvBuffer=Buffer.alloc(0),this.rejectAllPending(d);let g=this.state==="CONNECTING",v=Cn(this.endpointPath,this.realYscbRoot,this.platform);if(!v){this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.currentBootId=null,this.currentPort=null,this.setState("SLEEPING");return}if(v.boot_id===p&&v.port===m){if(this.currentBootId=null,this.currentPort=null,g&&d==="RPC_TRANSPORT_ERROR"&&p!==null&&this.bootRetryCount<_n.length){let y=_n[this.bootRetryCount];this.bootRetryBootId=p,this.bootRetryCount+=1,this.setState("SLEEPING"),this.clearRetryTimer(),this.retryTimer=setTimeout(()=>{this.retryTimer=null,this.state==="SLEEPING"&&this.tryConnectFromDisk(!1)},y);return}this.staleBootId=p,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.setState("SLEEPING");return}this.bootRetryBootId=v.boot_id,this.bootRetryCount=0,this.connectEndpoint(v)};r.on("connect",()=>{if(s!==this.connectionEpoch)return;let d=Dt({kind:"hello",stream_id:0,payload:{protocol:Sn,auth_token:e.auth_token,boot_id:e.boot_id,workspace_root:this.realYscbRoot}});r.write(d)}),r.on("data",d=>{s===this.connectionEpoch&&(this.recvBuffer=this.recvBuffer.length===0?d:Buffer.concat([this.recvBuffer,d]),this.drainFrames(s,e.boot_id,a))}),r.on("error",()=>l("RPC_TRANSPORT_ERROR")),r.on("close",()=>l("RPC_TRANSPORT_CLOSED"))}drainFrames(e,n,s){for(;this.recvBuffer.length>=4;){let r=this.recvBuffer.readUInt32BE(0);if(r>At){this.disconnectToSleeping("FRAME_TOO_LARGE");return}if(this.recvBuffer.length<4+r)return;let a=this.recvBuffer.subarray(4,4+r).toString("utf8");this.recvBuffer=this.recvBuffer.length===4+r?Buffer.alloc(0):this.recvBuffer.subarray(4+r);let l;try{l=JSON.parse(a)}catch{this.disconnectToSleeping("FRAME_JSON_INVALID");return}if(e!==this.connectionEpoch)return;this.handleInboundFrame(l,n,s)}}handleInboundFrame(e,n,s){if(e.kind==="hello_ack"&&e.stream_id===0){clearTimeout(s),e.payload?.ok===!0&&e.payload?.protocol===Sn&&e.payload?.boot_id===n?(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.setState("ONLINE")):(this.staleBootId=n,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.disconnectToSleeping("HELLO_REJECTED"));return}if(e.kind==="control_ack"&&e.stream_id===0){let r=typeof e.meta?.req_id=="string"?e.meta.req_id:"",a=this.pendingControls.get(r);a&&(clearTimeout(a.timer),this.pendingControls.delete(r),a.resolve(e.payload??{}));return}if(e.kind==="call_result"&&e.stream_id>0){let r=this.pendingCalls.get(e.stream_id);if(r){clearTimeout(r.timer),this.pendingCalls.delete(e.stream_id);let a=e.payload&&typeof e.payload=="object"?e.payload:{},l=typeof e.meta?.error_code=="string"?e.meta.error_code:"",d=typeof e.meta?.error_message=="string"?e.meta.error_message:"";a.ok!==!0&&!a.error&&(l||d)?r.resolve({...a,ok:!1,error:{code:l||"RPC_ERROR",message:d||"Daemon task rejected."}}):r.resolve(a)}}}disconnectToSleeping(e){if(this.clearRetryTimer(),this.connectionEpoch+=1,this.socket){let n=this.socket;this.socket=null,n.removeAllListeners(),n.destroy()}this.recvBuffer=Buffer.alloc(0),this.currentBootId=null,this.currentPort=null,this.rejectAllPending(e),this.state!=="STOPPING"&&this.setState("SLEEPING")}waitForOnline(e=1e4){return this.state==="ONLINE"?Promise.resolve():this.state==="STOPPING"?Promise.reject(new Error("EXTENSION_DISPOSED")):new Promise((n,s)=>{let r={resolve:n,reject:s,timer:setTimeout(()=>{this.onlineWaiters=this.onlineWaiters.filter(a=>a!==r),s(new Error(`Timed out waiting ${e}ms for daemon HELLO_ACK.`))},e)};this.onlineWaiters.push(r),this.tryConnectFromDisk(!0)})}sendControl(e,n,s=5e3){if(this.state!=="ONLINE"||!this.socket)return Promise.reject(new Error("RPC_NOT_ONLINE"));let r=En.randomBytes(12).toString("hex"),a=Dt({kind:e,stream_id:0,payload:n,meta:{req_id:r}});return new Promise((l,d)=>{let p=setTimeout(()=>{this.pendingControls.delete(r),d(new Error(`Control frame '${e}' timed out after ${s}ms.`))},s);this.pendingControls.set(r,{resolve:l,reject:d,timer:p}),this.socket.write(a)})}async queryStatus(e=3e3){let n=await this.sendControl("control_status",{},e);return n.ok===!0&&n.status&&typeof n.status=="object"?n.status:null}callTask(e,n,s={}){if(this.state!=="ONLINE"||!this.socket)return Promise.reject(new Error(`RPC_NOT_ONLINE (task=${e})`));let r=s.priority??"background",a=s.allowConditional??!1,l=s.timeoutMs??15e3,d=this.allocateStreamId(),p={task_id:e,raw_input:n,workspace_root:this.realYscbRoot,caller_cwd:this.realHostDir,caller_env:{},caller_surface:"sdk",priority:r,approval_scope:[],allow_conditional:a,timeout_ms:l,propagation:{},client_owns_flight_logs:!1,include_presentation:!1},m=Dt({kind:"call_start",stream_id:d,payload:p});return new Promise((g,v)=>{let y=setTimeout(()=>{this.pendingCalls.delete(d),this.logFn(`RPC timeout (task=${e}, stream=${d}, code=TASK_TIMEOUT).`),v(new Error(`RPC timeout (task=${e}, stream=${d}, code=TASK_TIMEOUT).`))},l);this.pendingCalls.set(d,{taskId:e,resolve:g,reject:v,timer:y}),this.socket.write(m)})}dispose(){this.setState("STOPPING"),this.disconnectToSleeping("EXTENSION_DISPOSED")}};function ve(t){if(t.ok!==!0){let e=t.error,n=typeof e?.code=="string"?e.code:"RPC_ERROR",s=typeof e?.message=="string"?e.message:"Daemon task failed.";throw new Error(`[${n}] ${s}`)}return t.raw_value}var ue=Y(require("node:fs")),Mt=Y(require("node:path")),Rt=2*1024*1024,No=3e4;function Pn(t){if(t.includes("\0"))return{argv:[],error:"Command contains forbidden NUL byte."};let e=[],n="",s=!1,r=null,a=!1;for(let l=0;l<t.length;l+=1){let d=t[l];if(a){n+=d,s=!0,a=!1;continue}if(r==="'"){d==="'"?r=null:n+=d;continue}if(r==='"'){d==='"'?r=null:d==="\\"&&l+1<t.length&&(t[l+1]==='"'||t[l+1]==="\\")?a=!0:n+=d;continue}if(d==="'"||d==='"'){r=d,s=!0;continue}if(d==="\\"&&l+1<t.length&&(t[l+1]===" "||t[l+1]==="'"||t[l+1]==='"')){a=!0,s=!0;continue}if(/\s/.test(d)){s&&(e.push(n),n="",s=!1);continue}n+=d,s=!0}return a&&(n+="\\",s=!0),r!==null?{argv:[],error:`Unclosed ${r} quote in command.`}:(s&&e.push(n),e.length>0&&e[0].toLowerCase()==="yscb"&&e.shift(),{argv:e})}function Po(t){let e=t.trim();if(!e)return null;try{let n=JSON.parse(e);if(!n||typeof n!="object"||Array.isArray(n))return null;let s=typeof n.task_id=="string"?n.task_id:"";if(!s)return null;let r=Array.isArray(n.args)?n.args.filter(a=>typeof a=="string"):[];return{ts_utc:typeof n.ts_utc=="string"?n.ts_utc:"",epoch_ms:typeof n.epoch_ms=="number"&&Number.isFinite(n.epoch_ms)?n.epoch_ms:0,trace_id:typeof n.trace_id=="string"?n.trace_id:"",pid:typeof n.pid=="number"&&Number.isFinite(n.pid)?n.pid:-1,task_id:s,args:r,caller_mode:typeof n.caller_mode=="string"?n.caller_mode.toLowerCase():"unknown",executed_hot:n.executed_hot===!0,exit_code:typeof n.exit_code=="number"&&Number.isFinite(n.exit_code)?n.exit_code:0,ok:n.ok!==!1,error_code:typeof n.error_code=="string"?n.error_code:"",duration_ms:typeof n.duration_ms=="number"&&Number.isFinite(n.duration_ms)?n.duration_ms:0}}catch{return null}}function To(t){return t===""?'""':/[\s"']/.test(t)?`"${t.replace(/\\/g,"\\\\").replace(/"/g,'\\"')}"`:t}function Do(t){let e=/T(\d{2}:\d{2}:\d{2})/.exec(t);return e?e[1]:new Date().toISOString().slice(11,19)}function Ot(t){let e=Do(t.ts_utc),n=t.caller_mode.toUpperCase(),r=`[${n==="SDK"?" SDK ":n.padEnd(5)}]`,a;t.caller_mode==="agent"?a=`\x1B[36m${r}\x1B[0m`:t.caller_mode==="human"?a=`\x1B[32m${r}\x1B[0m`:t.caller_mode==="event"?a=`\x1B[35m${r}\x1B[0m`:a=`\x1B[33m${r}\x1B[0m`;let l=t.executed_hot?"\x1B[90m[HOT]\x1B[0m ":"\x1B[90m[COLD]\x1B[0m",d=t.ok?"\x1B[32m✓\x1B[0m":"\x1B[31m✗\x1B[0m",p=t.args.length>0?t.args.map(To).join(" "):t.task_id,m=`\x1B[90m(${Math.round(t.duration_ms)}ms)\x1B[0m`,g=t.ok?"":` \x1B[31m[${t.error_code||`exit=${t.exit_code}`}]\x1B[0m`;return`\x1B[90m${e}\x1B[0m ${a} ${l} ${d} ${p} ${m}${g}\r
`}var lt=class{active=new Set;recent=new Map;trackStart(e){typeof e=="number"&&e>0&&this.active.add(e)}trackExit(e,n=Date.now()){typeof e=="number"&&e>0&&(this.active.delete(e),this.recent.set(e,n+No))}isSelfPid(e,n=Date.now()){if(e<=0)return!1;if(this.active.has(e))return!0;let s=this.recent.get(e);return s===void 0?!1:s>=n?!0:(this.recent.delete(e),!1)}prune(e=Date.now()){for(let[n,s]of this.recent.entries())s<e&&this.recent.delete(n)}},ct=class{perfDir;offsets=new Map;remainders=new Map;constructor(e){this.perfDir=Mt.join(e,".cache","logs","perf")}listRegularJsonlFiles(){let e;try{e=ue.readdirSync(this.perfDir).filter(s=>s.endsWith(".jsonl")).sort()}catch{return[]}let n=[];for(let s of e){let r=Mt.join(this.perfDir,s);try{let a=ue.lstatSync(r);if(a.isSymbolicLink()||!a.isFile())continue;n.push({name:s,fullPath:r,size:a.size})}catch{continue}}return n}seedToCurrentEof(){this.offsets.clear(),this.remainders.clear();for(let e of this.listRegularJsonlFiles())this.offsets.set(e.name,e.size)}pollNewRecords(){let e=this.listRegularJsonlFiles(),n=new Set,s=[];for(let r of e){n.add(r.name);let a=this.offsets.get(r.name);if((a===void 0||r.size<a)&&(a=0,this.remainders.delete(r.name)),r.size<=a){this.offsets.set(r.name,r.size);continue}let l=a,d=r.size-l;d>Rt&&(l=r.size-Rt,d=Rt,this.remainders.delete(r.name));let p,m=null;try{m=ue.openSync(r.fullPath,"r"),p=Buffer.allocUnsafe(d);let I=ue.readSync(m,p,0,d,l);p=p.subarray(0,I),this.offsets.set(r.name,l+I)}catch{continue}finally{if(m!==null)try{ue.closeSync(m)}catch{}}let g=this.remainders.get(r.name),v=g&&g.length>0?Buffer.concat([g,p]):p,y=0,w=v.indexOf(10,y);for(;w!==-1;){let I=v.subarray(y,w).toString("utf8"),_=Po(I);_&&s.push(_),y=w+1,w=v.indexOf(10,y)}y<v.length?this.remainders.set(r.name,Buffer.from(v.subarray(y))):this.remainders.delete(r.name)}for(let r of Array.from(this.offsets.keys()))n.has(r)||(this.offsets.delete(r),this.remainders.delete(r));return s}};var G=Y(require("node:fs")),Pe=Y(require("node:path"));function Ao(t,e=0,n=65536){let s=null;try{s=G.openSync(t,"r");let r=G.fstatSync(s),a=e;r.size<a&&(a=0);let l=r.size-a;if(l<=0)return{entries:[],nextOffset:a};let d=a,p=l;l>n&&(d=r.size-n,p=n);let m=Buffer.allocUnsafe(p),g=G.readSync(s,m,0,p,d),v=m.subarray(0,g),y=d+g,w=v;if(d>0){let R=v.indexOf(10);if(R===-1)return{entries:[],nextOffset:y};w=v.subarray(R+1)}let I=w.toString("utf8"),_=[];for(let R of I.split(/\r?\n/)){let B=R.trim();if(B)try{let j=JSON.parse(B);j&&typeof j=="object"&&!Array.isArray(j)&&_.push(j)}catch{}}return{entries:_,nextOffset:y}}catch{return{entries:[],nextOffset:e}}finally{if(s!==null)try{G.closeSync(s)}catch{}}}function Te(t){let e=null;try{e=G.openSync(t,"r");let n=G.readFileSync(e,"utf8");return JSON.parse(n)}catch{return null}finally{if(e!==null)try{G.closeSync(e)}catch{}}}function It(t,e,n){try{let s=ae(t,e);return s.exists?Te(s.realPath):null}catch(s){return n?.(s),null}}function ut(t,e){try{let n=ae(t,e);if(!n.exists)return null;let s=G.lstatSync(n.realPath);return!s.isFile()||s.isSymbolicLink()?null:`${s.mtimeMs}:${s.size}`}catch{return null}}function Dn(t,e,n){if(!/^[a-z][a-z0-9_-]{0,63}$/.test(n))throw new Error(`Invalid module ID: '${n}'`);let s=Pe.join(t,".vscode","schemas","config",`${n}.schema.json`),r=Pe.join(e,"config",n,"config.project.json"),a=Te(s),l=Te(r)??{};return{schema:a,projectLayer:l}}function Tn(t){return(typeof t.task_id=="string"?t.task_id:"")!=="core.daemon.start"?!1:(Array.isArray(t.args)?t.args:[]).some(s=>s==="--supervisor"||s==="--console")?!0:typeof t.duration_ms=="number"&&t.duration_ms>6e4}function An(t,e){let n=new Map,s=new Map,r=t?.by_task;if(r&&typeof r=="object"&&!Array.isArray(r))for(let[p,m]of Object.entries(r)){if(!m||typeof m!="object"||Array.isArray(m))continue;let g=m,v=typeof g.avg_ms=="number"?g.avg_ms:typeof g.max_ms=="number"?g.max_ms:0,y=typeof g.count=="number"?g.count:void 0,w=`online:${p}`;n.set(w,{turn_id:w,task_id:p,duration_ms:v,source:"online",count:y}),s.set(p,w)}let a=t?.recent_turns??t?.turns;if(Array.isArray(a))for(let p of a){if(!p||typeof p!="object"||Array.isArray(p))continue;let m=p;if(Tn(m))continue;let g=typeof m.trace_id=="string"?m.trace_id:typeof m.turn_id=="string"?m.turn_id:"",v=typeof m.task_id=="string"?m.task_id:"unknown",y=typeof m.duration_ms=="number"?m.duration_ms:0;g&&n.set(g,{turn_id:g,task_id:v,duration_ms:y,source:"online"})}let l=new Set,d=new Map;for(let p=e.length-1;p>=0;p-=1){let m=e[p];if(Tn(m))continue;let g=typeof m.trace_id=="string"?m.trace_id:typeof m.turn_id=="string"?m.turn_id:"";if(!g||n.has(g)||l.has(g))continue;l.add(g);let v=typeof m.task_id=="string"?m.task_id:"unknown",y=typeof m.duration_ms=="number"?m.duration_ms:0,w=typeof m._source_uri=="string"?m._source_uri:void 0,I=s.get(v);if(I){let R=n.get(I);R&&!R.source_uri&&w&&n.set(I,{...R,source_uri:w});continue}let _=d.get(v);_?(_.sumMs+=y,_.count+=1):d.set(v,{firstTurnId:g,sumMs:y,count:1,latestSourceUri:w})}for(let[p,m]of d.entries())n.set(m.firstTurnId,{turn_id:m.firstTurnId,task_id:p,duration_ms:m.sumMs/m.count,source:"disk",count:m.count,source_uri:m.latestSourceUri});return Array.from(n.values())}function Lt(t,e){let n=Pe.join(t,".cache","logs",e);try{let s=G.readdirSync(n).filter(l=>l.endsWith(".jsonl")),r=null,a=-1;for(let l of s)try{let d=G.lstatSync(Pe.join(n,l));if(!d.isFile()||d.isSymbolicLink())continue;(d.mtimeMs>a||d.mtimeMs===a&&(r===null||l>r))&&(a=d.mtimeMs,r=l)}catch{}return r?`cache://logs/${e}/${r}`:null}catch{return null}}var dt=class{perfDir;fileCache=new Map;constructor(e){this.perfDir=Pe.join(e,".cache","logs","perf")}scan(){let e;try{e=G.readdirSync(this.perfDir).filter(p=>p.endsWith(".jsonl")).sort()}catch{return this.fileCache.clear(),{latestPerfLogUri:null,entries:[]}}let n=null,s=-1,r=[];for(let p of e){let m=Pe.join(this.perfDir,p);try{let g=G.lstatSync(m);if(!g.isFile()||g.isSymbolicLink())continue;r.push({name:p,fullPath:m,mtimeMs:g.mtimeMs,size:g.size}),(g.mtimeMs>s||g.mtimeMs===s&&(n===null||p>n))&&(s=g.mtimeMs,n=p)}catch{continue}}let a=r.slice(-3),l=new Set(a.map(p=>p.name));for(let p of Array.from(this.fileCache.keys()))l.has(p)||this.fileCache.delete(p);let d=[];for(let p of a){let m=this.fileCache.get(p.name);if(m&&m.mtimeMs===p.mtimeMs&&m.size===p.size){for(let w of m.entries)d.push(w);continue}let g=Ao(p.fullPath,0,65536),v=`cache://logs/perf/${p.name}`,y=g.entries.map(w=>({...w,_source_uri:v}));this.fileCache.set(p.name,{mtimeMs:p.mtimeMs,size:p.size,entries:y});for(let w of y)d.push(w)}return{latestPerfLogUri:n?`cache://logs/perf/${n}`:null,entries:d}}};function We(t,e){if(!t||typeof t!="object"||Array.isArray(t))return null;let n=t[e];return n&&typeof n=="object"&&!Array.isArray(n)?n:null}var Ro=4,Mo=350,Oo=12,Rn=1e3,Mn=/^[a-z][a-z0-9_-]{0,63}$/,Io=new Set(["core","vscode-support"]),Lo=new Set([".git","node_modules",".venv","__pycache__"]);function In(t,e,n=!1){let s=t.replace(/\\/g,"/").replace(/^\/+/,""),r=s.split("/");for(let a of r)if(Lo.has(a))return!0;if(!n){let a=e.replace(/\\/g,"/").replace(/^\.\//,"").replace(/\/+$/,""),l=a&&a!=="."?`${a}/.cache/`:".cache/";if(s.startsWith(l)||s.includes("/.cache/"))return!0}return!1}var pt=class{constructor(e=Mo,n=Ro){this.debounceMs=e;this.maxConcurrent=n}timers=new Map;inFlight=new Set;dirty=new Set;visible=new Map;stale=new Set;suspended=new Set;runners=new Map;waitQueue=[];activeCount=0;disposed=!1;register(e,n,s=!0){this.runners.set(e,n),this.visible.set(e,s)}setVisible(e,n){return this.visible.set(e,n),n&&this.stale.has(e)&&!this.suspended.has(e)?(this.stale.delete(e),this.triggerNow(e),!0):!1}setSuspended(e,n){if(n){this.suspended.add(e);let r=this.timers.get(e);r&&(clearTimeout(r),this.timers.delete(e)),this.dirty.delete(e),this.stale.delete(e);return}this.suspended.delete(e)&&(this.visible.get(e)===!1?this.stale.add(e):this.triggerNow(e))}scheduleDebounced(e){if(this.disposed||this.suspended.has(e))return;if(this.visible.get(e)===!1){this.stale.add(e);return}let n=this.timers.get(e);n&&clearTimeout(n);let s=setTimeout(()=>{this.timers.delete(e),this.triggerNow(e)},this.debounceMs);this.timers.set(e,s)}triggerNow(e){if(!(this.disposed||this.suspended.has(e))){if(this.visible.get(e)===!1){this.stale.add(e);return}if(this.inFlight.has(e)){this.dirty.add(e);return}this.executeSingleFlight(e)}}acquireSlot(){return this.activeCount<this.maxConcurrent?(this.activeCount+=1,Promise.resolve()):new Promise(e=>{this.waitQueue.push(()=>{this.activeCount+=1,e()})})}releaseSlot(){this.activeCount=Math.max(0,this.activeCount-1);let e=this.waitQueue.shift();e&&e()}async executeSingleFlight(e){let n=this.runners.get(e);if(n){this.inFlight.add(e);try{await this.acquireSlot();try{this.disposed||await n()}catch{}finally{this.releaseSlot()}}finally{this.inFlight.delete(e),!this.disposed&&!this.suspended.has(e)&&this.dirty.has(e)&&(this.dirty.delete(e),this.visible.get(e)!==!1?this.executeSingleFlight(e):this.stale.add(e))}}}dispose(){this.disposed=!0;for(let e of this.timers.values())clearTimeout(e);this.timers.clear(),this.dirty.clear(),this.stale.clear()}};function Ln(t){let e=0;function n(s,r){if(r>Oo||e>=Rn)return[];let a=[];for(let l of s){if(e>=Rn)break;e+=1;let d=Array.isArray(l.children)?n(l.children,r+1):[];a.push({...l,children:d})}return a}return n(Array.isArray(t.nodes)?t.nodes:[],1)}function pe(t){if(!t||typeof t!="object")return null;let e=typeof t.resource_uri=="string"&&t.resource_uri.trim()?t.resource_uri.trim():null,n=t.command?.kind==="open_file"&&typeof t.command.target_uri=="string"&&t.command.target_uri.trim()?t.command.target_uri.trim():null,s=e??n;if(!s)return null;let r=t.resource_kind==="dir"?"dir":"file",a=r==="file"&&s.toLowerCase().endsWith(".md");return{uri:s,kind:r,isMarkdown:a}}function $n(t,e){let n=[],s=pe(t);if(s&&(n.push("res:any",s.kind==="dir"?"res:dir":"res:file"),s.isMarkdown&&n.push("res:md")),Array.isArray(t.action_ids)&&t.action_ids.length>0)for(let r of t.action_ids)e.has(r)&&n.push(`act:${r}`);return n.length>0?`yscbNode ${n.join(" ")}`:void 0}function jn(t,e,n,s){let r=pe(n),a=Array.isArray(n.action_ids)?n.action_ids.filter(d=>s.has(d)):[];if(!r&&a.length===0)return null;let l={webviewSection:"yscbNode",preventDefaultContextMenuItems:!0,yscbViewId:t,yscbNodeId:e};r&&(l.yscbResAny=!0,r.kind==="dir"?l.yscbResDir=!0:(l.yscbResFile=!0,r.isMarkdown&&(l.yscbResMd=!0)));for(let d of a)l[`yscbAct_${d}`]=!0;return l}var ft=class{lastBootId=null;lastTasksHandled=null;selfBudget=0;inFlightSelf=0;preAbsorbedInFlight=0;recordSelfDispatch(){this.selfBudget+=1}cancelSelfDispatch(){this.selfBudget>0&&(this.selfBudget-=1)}beginSelfCall(){this.inFlightSelf+=1}finishSelfCall(e){if(this.inFlightSelf>0&&(this.inFlightSelf-=1),this.preAbsorbedInFlight>0){this.preAbsorbedInFlight-=1;return}e&&this.lastBootId!==null&&(this.selfBudget+=1)}reset(){this.lastBootId=null,this.lastTasksHandled=null,this.selfBudget=0,this.inFlightSelf=0,this.preAbsorbedInFlight=0}observeSnapshot(e,n){if(this.lastBootId===null||this.lastTasksHandled===null)return this.lastBootId=e,this.lastTasksHandled=n,this.selfBudget=0,this.preAbsorbedInFlight=0,!1;if(e!==this.lastBootId)return this.lastBootId=e,this.lastTasksHandled=n,this.selfBudget=0,this.preAbsorbedInFlight=0,!0;let s=Math.max(0,n-this.lastTasksHandled);if(this.lastTasksHandled=n,s===0)return!1;let r=Math.min(s,this.selfBudget);this.selfBudget-=r;let a=s-r;if(a>0){let l=Math.max(0,this.inFlightSelf-this.preAbsorbedInFlight),d=Math.min(a,l);this.preAbsorbedInFlight+=d,a-=d}return a>0}};function $o(t,e){let n=t.replace(/\\/g,"/").replace(/^\/+/,"");for(let s of e){let r=s.replace(/\\/g,"/").replace(/^\/+/,"").replace(/\/+$/,"");if(!(!r||r===".")&&(n===r||n.startsWith(`${r}/`)))return!0}return!1}function Bn(t,e){let n=t.filter(r=>r.relPosixPath&&!$o(r.relPosixPath,e)).sort((r,a)=>r.relPosixPath.localeCompare(a.relPosixPath));if(n.length===0)return null;let s=n.slice(0,100).map(r=>{let a=r.relPosixPath.lastIndexOf("/"),l=a>=0?r.relPosixPath.slice(a+1):r.relPosixPath,d=a>=0?r.relPosixPath.slice(0,a):"",p=`project://${r.relPosixPath}`;return{id:`yscb:git:file:${r.relPosixPath}`,label:`${r.badge}  ${l}`,description:d,tooltip:`[${r.badge}] ${r.relPosixPath} (Click for Git Diff)`,icon:"diff",icon_color:r.badgeColor,command:{kind:"open_git_diff",target_uri:p},resource_uri:p,resource_kind:"file"}});return n.length>100&&s.push({id:"yscb:git:overflow",label:`… and ${n.length-100} more changed file(s)`,icon:"ellipsis",icon_color:"muted"}),{id:"yscb:git:changed",label:`Changed Files (${n.length})`,icon:"git-branch",icon_color:"blue",expanded:!1,children:s}}function Fn(t,e){if(!e)return[...t];let n=[...t],s=n.findIndex(r=>Array.isArray(r.children)&&r.children.length>0);return s>=0?n.splice(s,0,e):n.push(e),n}function fe(t){return Io.has(t)}function Vn(t,e,n){if(!Mn.test(e))throw new Error(`Invalid module ID: '${e}'`);let s=new Set;for(let r of t)typeof r=="string"&&Mn.test(r)&&s.add(r);return n?s.add(e):s.delete(e),Array.from(s).sort()}function $t(t){let e=Number.isFinite(t)&&t>=0?Math.floor(t):0;if(e<60)return`${e}s`;let n=Math.floor(e/60),s=e%60;if(n<60)return s>0?`${n}m ${s}s`:`${n}m`;let r=Math.floor(n/60),a=n%60;return a>0?`${r}h ${a}m`:`${r}h`}function jt(t){if(!t||typeof t!="object"||Array.isArray(t))return null;let e=t.draining===!0,n=t.quiesced===!0,s=t.resuming===!0,r=t.reloading_all===!0,a=Array.isArray(t.reloading_modules)?t.reloading_modules.map(p=>String(p)).filter(p=>p.length>0):[],l=typeof t.quiesce_waiters=="number"&&t.quiesce_waiters>0?t.quiesce_waiters:0;if(!e&&!n&&!s&&!r&&a.length===0&&l===0)return null;let d=[];return n&&d.push("quiesced"),e&&d.push("draining"),s&&d.push("resuming"),r&&d.push("reloading_all"),a.length>0&&d.push(`reloading=[${a.join(", ")}]`),typeof t.epoch=="number"&&d.push(`epoch=${t.epoch}`),t.leased===!0&&d.push("leased"),l>0&&d.push(`waiters=${l}`),d.join(", ")}function Se(t,e=0){return typeof t=="number"&&Number.isFinite(t)?t:e}function On(t){let e=Number.isFinite(t)&&t>=0?Math.floor(t):0;if(e<60)return"<1m";let n=Math.floor(e/60);if(n<60)return`${n}m`;let s=Math.floor(n/60),r=n%60;return r>0?`${s}h ${r}m`:`${s}h`}function Bt(t,e,n=null){if(n==="reloading")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · RELOADING",tooltip:`**YS-Codebase Daemon** — Reloading workspace modules...

Click to open the YS-Codebase panel.`,severity:"normal"};if(n==="starting"||t==="CONNECTING")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · STARTING",tooltip:`**YS-Codebase Daemon** — Connecting...

Click to open the YS-Codebase panel.`,severity:"normal"};if(n==="stopping"||t==="STOPPING")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · STOPPING",tooltip:`**YS-Codebase Daemon** — Stopping...

Click to open the YS-Codebase panel.`,severity:"warning"};if(!e||t!=="ONLINE")return{text:"$(circle-slash) YSCB",collapsedTitle:"Daemon · OFFLINE",tooltip:["**YS-Codebase Daemon** — `OFFLINE`","","Daemon is sleeping (will not auto-wake).","","[$(play) Start Daemon](command:yscb.startDaemon) · [$(output) Latest Log](command:yscb.openLatestDaemonLog)"].join(`
`),severity:"normal"};let s=Math.round(Se(e.daemon_rss_mb)),r=e.idle_ttl_remaining_sec===null?"exempt":`~${On(Se(e.idle_ttl_remaining_sec))}`,a=On(Se(e.uptime_sec)),l=Array.isArray(e.degraded_modules)?e.degraded_modules:[],d=Se(e.background_error_count),p=Array.isArray(e.active_locks)?e.active_locks:[],m=Array.isArray(e.active_tier1_workers)?e.active_tier1_workers:[],g=Math.max(Se(e.total_in_flight_tasks),Array.isArray(e.in_flight_tasks)?e.in_flight_tasks.length:0),v=Se(e.active_foreground_calls)+Se(e.active_background_turns),y=jt(e.quiesce_state),w=e.quiesce_state,I=String(e.state||"UNKNOWN").toUpperCase(),_=I==="RELOADING"||!!(w&&typeof w=="object"&&!Array.isArray(w)&&(w.reloading_all===!0||Array.isArray(w.reloading_modules)&&w.reloading_modules.length>0)),R=!_&&(g>0||v>0||I!=="READY"),B=[];l.length>0&&B.push(`degraded:${l.length}`),d>0&&B.push(`bgErr:${d}`);let j="normal",x=_||R?"$(sync~spin)":"$(pulse)";B.length>0?(j=l.length>0?"error":"warning",x="$(warning)"):y&&!_&&(j="warning",x="$(debug-pause)");let C=`${x} YSCB`,H=_?`Daemon · RELOADING (${s}M)`:R?`Daemon · RUNNING (${s}M)`:B.length>0?`Daemon · ${I} (${B.join(", ")})`:`Daemon · READY (${s}M)`,Q=[`**YS-Codebase Daemon** — \`${_?"RELOAD":R?"RUNNING":I}\``,"",`- **PID / Port**: \`${e.pid}\` / \`${e.port}\``,`- **Memory / Uptime**: \`~${s} MiB\` · \`${a}\``,`- **Idle TTL**: \`${r}\``,`- **Tasks**: handled \`${Se(e.tasks_handled)}\` · in-flight \`${g}\` · workers \`${m.length}\``,`- **Health**: locks \`${p.length}\` · degraded \`${l.length}\` · bg errors \`${d}\``];return y&&Q.push(`- **Quiesce**: \`${y}\``),Q.push("","[$(refresh) Reload](command:yscb.reloadDaemon) · [$(debug-stop) Stop](command:yscb.stopDaemon) · [$(output) Daemon Log](command:yscb.openLatestDaemonLog)"),{text:C,collapsedTitle:H,tooltip:Q.join(`
`),severity:j}}function Z(t,e=0){return typeof t=="number"&&Number.isFinite(t)?t:e}function Jn(t,e,n,s,r,a){let l=Object.entries(a).map(([N,O])=>({scheme:N,rel:O})),d=[...s].sort((N,O)=>O.duration_ms-N.duration_ms).slice(0,8).map(N=>({taskId:N.task_id,avgMs:N.duration_ms,count:N.count,sourceUri:N.source_uri}));if(!e||t!=="ONLINE"){let N=n==="starting"||t==="CONNECTING"?"STARTING":n==="stopping"||t==="STOPPING"?"STOPPING":"OFFLINE";return{connectionState:t,busyAction:n,online:!1,badgeText:N,badgeTone:N==="OFFLINE"?"muted":"yellow",pidPort:"-",memoryValue:"-",memorySub:"-",uptimeValue:"-",tasksValue:"0",healthValue:"-",healthSub:"0L · 0E",healthTone:"muted",inFlightCount:0,inFlightTask:"",inFlightTooltip:"Daemon is sleeping (zero auto-wake).",alerts:[],workers:[],schedules:[],perfRows:d,logs:r,uriSpaces:l}}let p=e.quiesce_state,m=jt(p),g=String(e.state||"UNKNOWN").toUpperCase(),v=n==="reloading"||g==="RELOADING"||!!(p&&typeof p=="object"&&!Array.isArray(p)&&(p.reloading_all===!0||Array.isArray(p.reloading_modules)&&p.reloading_modules.length>0)),y=Array.isArray(e.in_flight_tasks)?e.in_flight_tasks:[],w=Math.max(Z(e.total_in_flight_tasks),y.length),I=Z(e.queued_background_events),_=Z(e.active_foreground_calls)+Z(e.active_background_turns),R=!v&&(w>0||_>0||g!=="READY"),B=Array.isArray(e.degraded_modules)?e.degraded_modules:[],j=Array.isArray(e.recent_background_errors)?e.recent_background_errors:[],x=Math.max(Z(e.background_error_count),j.length),C=Array.isArray(e.active_locks)?e.active_locks:[],H=Array.isArray(e.active_tier1_workers)?e.active_tier1_workers:[],_e=Array.isArray(e.periodic_schedules)?e.periodic_schedules:[],Q=v?"RELOAD":R?"RUNNING":g,z="green";B.length>0||x>0?(B.length>0&&(Q="DEGRADED"),z="red"):(v||m)&&(z="yellow");let De=H.reduce((N,O)=>N+Z(O.rss_mb),0),Ue=H.length>0?`+${De.toFixed(0)}M · ${H.length}w`:"daemon",ee=[];for(let N of B)ee.push({tone:"red",icon:"error",text:`Degraded: ${N}`});m&&ee.push({tone:"yellow",icon:"debug-pause",text:`Quiesce: ${m}`});for(let N of j.slice(0,5)){let O=N;ee.push({tone:"red",icon:"error",text:`${String(O.code??"BG_ERROR")}: ${String(O.source_task??O.task_id??"unknown")} — ${String(O.message??"")}`})}for(let N of C.slice(0,6)){let O=N,ge=`Lock ${String(O.resource_key??O.name??"?")} [${String(O.mode??"locked")}]`;ee.push({tone:"yellow",icon:"lock",text:ge})}let te=y.map(N=>{let O=N,ge=String(O.task_id??"unknown"),$e=String(O.priority??"fg"),Ce=Math.round(Z(O.elapsed_ms));return{taskId:ge,prio:$e,elapsed:Ce}}),he=w+I,ne="";te.length>0?ne=te[0].taskId:I>0?ne="queued":v?ne="reloading":g!=="READY"?ne=g.toLowerCase():_>0&&(ne="background");let oe=te.map((N,O)=>`${O+1}. ${N.taskId} [${N.prio}] ${N.elapsed}ms`);w>te.length&&oe.push(`… +${w-te.length} more active`),I>0&&oe.push(`Queued background events: ${I}`);let He=oe.length>0?oe.join(`
`):v?"Daemon is reloading modules.":g!=="READY"?`Daemon phase: ${g}`:_>0?`Active daemon turns: ${_}`:"No active or queued tasks.",ze=H.map(N=>{let O=N,ge=String(O.group??O.venv_group??"worker"),$e=Z(O.pid),Ce=Z(O.rss_mb).toFixed(1),gt=Z(O.peak_rss_mb).toFixed(0),be=Z(O.recycle_count);return{group:ge,meta:`${$e} · ${Ce}M/${gt}M${be>0?` r${be}`:""}`}}),Le=_e.map(N=>{let O=N.next_due_in_sec===null?"":` · ${$t(N.next_due_in_sec)}`,ge=N.in_flight?"RUN":N.enabled?"ON":"OFF";return{taskId:N.task_id,enabled:N.enabled,meta:`${ge} ${Math.round(N.interval_sec)}s${O}`}});return{connectionState:t,busyAction:n,online:!0,badgeText:Q,badgeTone:z,pidPort:`${e.pid}:${e.port}`,memoryValue:`${Z(e.daemon_rss_mb).toFixed(1)} MiB`,memorySub:Ue,uptimeValue:$t(Z(e.uptime_sec)),tasksValue:String(Z(e.tasks_handled)),healthValue:B.length>0?"DEGRADED":x>0?"ERROR":m?"QUIESCED":"OK",healthSub:`${C.length}L · ${x}E`,healthTone:B.length>0||x>0?"red":m?"yellow":"",inFlightCount:he,inFlightTask:ne,inFlightTooltip:He,alerts:ee,workers:ze,schedules:Le,perfRows:d,logs:r,uriSpaces:l}}var Ft=`
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 4px 6px;
  font-family: var(--vscode-font-family);
  font-size: var(--vscode-font-size, 13px);
  color: var(--vscode-foreground);
  background: transparent;
  user-select: none;
}
.card {
  border: 1px solid var(--vscode-widget-border, var(--vscode-panel-border, rgba(128,128,128,0.22)));
  border-radius: 4px;
  background: var(--vscode-editorWidget-background, rgba(128,128,128,0.05));
  padding: 5px 7px;
  margin-bottom: 4px;
}
.card.clickable { cursor: pointer; }
.card.clickable:hover { border-color: var(--vscode-focusBorder, rgba(128,128,128,0.45)); }
.section-sep {
  height: 1px;
  background: var(--vscode-widget-border, rgba(128,128,128,0.22));
  margin: 5px 2px;
}
.hero-top, .card-top-row { display: flex; align-items: center; justify-content: space-between; gap: 6px; min-height: 20px; }
.badge {
  display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  font-size: 10px; font-weight: 700; letter-spacing: 0.35px;
  padding: 1.5px 7px; border-radius: 999px; white-space: nowrap; flex-shrink: 0;
  min-width: 68px;
  background: rgba(128,128,128,0.16); color: var(--vscode-foreground);
}
.dot { width: 6px; height: 6px; border-radius: 50%; display: inline-block; background: currentColor; flex-shrink: 0; }
.mono-sub {
  font-family: var(--vscode-editor-font-family, monospace);
  font-size: 11px; color: var(--vscode-descriptionForeground);
  font-variant-numeric: tabular-nums; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; min-width: 0;
}
.muted { color: var(--vscode-descriptionForeground); font-size: 11px; }
.subtitle-line {
  color: var(--vscode-descriptionForeground); font-size: 11px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  margin-top: 2px;
}
.tabnum { font-variant-numeric: tabular-nums; }
.title-line {
  font-size: 13px; font-weight: 600; line-height: 1.3;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  min-width: 0; flex: 1; margin-top: 2px;
}
.title-line.with-ico { display: flex; align-items: center; gap: 5px; }
.title-line > span.title-txt { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.title-line.inline-title { margin-top: 0; }
.breadcrumb {
  display: inline-flex; align-items: center; gap: 5px;
  font-size: 11px; color: var(--vscode-descriptionForeground);
  cursor: pointer; min-width: 0; flex: 1;
}
.breadcrumb > span.bc-txt { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.breadcrumb:hover { color: var(--vscode-textLink-foreground); text-decoration: underline; }
.prog-row { display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 11px; margin-top: 3px; min-width: 0; }
.prog-row.aligned { padding-left: 19px; }
.prog-lbl { flex: 1 1 auto; min-width: 0; }
.prog-cnt { flex: 0 0 auto; overflow: visible; text-overflow: clip; }
.bar-bg { fill: rgba(128,128,128,0.22); }
.bar-fg { fill: var(--vscode-testing-iconPassed, #3fb950); }
.bar-fg.tone-blue { fill: var(--vscode-textLink-foreground, #3794ff); }
.kpi-grid { display: grid; grid-template-columns: minmax(0,1fr) minmax(0,1fr); gap: 4px; margin-top: 5px; }
.kpi {
  border: 1px solid var(--vscode-widget-border, rgba(128,128,128,0.16));
  border-radius: 3px; padding: 3px 6px;
  background: rgba(128,128,128,0.03); min-width: 0;
}
.kpi-top { display: flex; align-items: baseline; justify-content: space-between; gap: 4px; }
.kpi-lbl { font-size: 9.5px; font-weight: 600; letter-spacing: 0.4px; color: var(--vscode-descriptionForeground); text-transform: uppercase; flex-shrink: 0; }
.kpi-sub { font-size: 10.5px; color: var(--vscode-descriptionForeground); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-variant-numeric: tabular-nums; }
.kpi-val-row { display: flex; align-items: baseline; justify-content: space-between; gap: 4px; margin-top: 1px; min-width: 0; }
.kpi-val { font-size: 12.5px; font-weight: 700; margin-top: 1px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-variant-numeric: tabular-nums; }
.kpi-val-row > .kpi-val { margin-top: 0; }
.section-box {
  border: 1px solid var(--vscode-widget-border, rgba(128,128,128,0.16));
  border-radius: 4px; padding: 3px 7px; margin-bottom: 4px;
  background: rgba(128,128,128,0.025);
}
.section-box.clickable { cursor: pointer; }
.section-box.clickable:hover { background: var(--vscode-list-hoverBackground); }
.if-inline { display: flex; align-items: center; gap: 6px; font-size: 11.5px; min-height: 19px; min-width: 0; }
.if-hdr { font-size: 10px; font-weight: 700; letter-spacing: 0.35px; color: var(--vscode-descriptionForeground); text-transform: uppercase; flex-shrink: 0; }
.if-task { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; text-align: right; color: var(--vscode-descriptionForeground); font-variant-numeric: tabular-nums; }
.if-num { flex-shrink: 0; white-space: nowrap; color: var(--vscode-descriptionForeground); font-variant-numeric: tabular-nums; }
.if-val { flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; text-align: right; min-width: 0; font-variant-numeric: tabular-nums; }
.alert-bar {
  border-left: 2.5px solid var(--vscode-list-warningForeground, #cca700);
  background: rgba(204,167,0,0.1); padding: 3px 6px; border-radius: 2px;
  font-size: 11px; margin-top: 4px; margin-bottom: 4px; word-break: break-word;
}
.alert-bar.tone-red { border-left-color: var(--vscode-testing-iconFailed, #f14c4c); background: rgba(241,76,76,0.12); }
.alert-bar.tone-muted { border-left-color: var(--vscode-descriptionForeground); background: rgba(128,128,128,0.08); }
details { margin-top: 2px; }
details > summary {
  cursor: pointer; list-style: none; display: flex; align-items: center; gap: 4px;
  padding: 2px 4px; border-radius: 3px; font-weight: 400; font-size: 12.5px; min-height: 22px;
}
details > summary::-webkit-details-marker { display: none; }
details > summary:hover { background: var(--vscode-list-hoverBackground); }
details > summary .chev {
  display: inline-flex; align-items: center; justify-content: center;
  width: 12px; height: 12px; color: var(--vscode-descriptionForeground); transition: transform 0.1s; flex-shrink: 0;
}
details[open] > summary .chev { transform: rotate(90deg); }
.drawer-body { padding-left: 10px; margin-top: 1px; }
.row {
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  padding: 1.5px 5px; border-radius: 3px; font-size: 12.5px; min-height: 21px; min-width: 0;
}
.row.flat-row { padding-left: 20px; }
.row.clickable { cursor: pointer; }
.row.clickable:hover { background: var(--vscode-list-hoverBackground); }
.row-left { display: flex; align-items: center; gap: 5px; min-width: 0; flex: 1; }
.row-ico { display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; width: 14px; height: 14px; color: var(--vscode-icon-foreground, currentColor); }
.row-ico svg { width: 14px; height: 14px; display: block; }
.row-lbl { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.row-desc { font-size: 11px; color: var(--vscode-descriptionForeground); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 45%; flex-shrink: 0; font-variant-numeric: tabular-nums; }
.tone-green { color: var(--vscode-testing-iconPassed, #3fb950); }
.tone-blue { color: var(--vscode-textLink-foreground, #3794ff); }
.tone-yellow { color: var(--vscode-list-warningForeground, #cca700); }
.tone-red { color: var(--vscode-testing-iconFailed, #f14c4c); }
.tone-muted { color: var(--vscode-descriptionForeground); }
.badge.tone-green { background: rgba(63,185,80,0.16); }
.badge.tone-blue { background: rgba(55,148,255,0.16); }
.badge.tone-yellow { background: rgba(204,167,0,0.18); }
.badge.tone-red { background: rgba(241,76,76,0.18); }
.ml-auto { margin-left: auto; }
.mt-3 { margin-top: 3px; }
.mb-3 { margin-bottom: 3px; }
.pill-btn {
  display: inline-flex; align-items: center; gap: 4px;
  border: 1px solid var(--vscode-widget-border, rgba(128,128,128,0.28));
  background: rgba(128,128,128,0.08); color: var(--vscode-foreground);
  border-radius: 3px; padding: 2px 7px; font-size: 11px; cursor: pointer; margin-right: 4px;
}
.pill-btn:hover { background: var(--vscode-list-hoverBackground); border-color: var(--vscode-focusBorder); }
.perf-row {
  display: grid; grid-template-columns: minmax(0,1fr) 44px 48px;
  align-items: center; gap: 6px; padding: 2px 4px; border-radius: 3px; font-size: 11.5px; min-height: 20px;
}
.perf-row.clickable { cursor: pointer; }
.perf-row.clickable:hover { background: var(--vscode-list-hoverBackground); }
.perf-bar-svg { display: block; width: 44px; height: 4px; }
.perf-val { text-align: right; font-family: var(--vscode-editor-font-family, monospace); font-size: 10.5px; color: var(--vscode-descriptionForeground); font-variant-numeric: tabular-nums; white-space: nowrap; }
.empty-msg { padding: 8px 6px; text-align: center; color: var(--vscode-descriptionForeground); font-size: 12px; }
#yscb-tip {
  position: fixed; z-index: 9999; pointer-events: none; display: none;
  max-width: calc(100vw - 12px); padding: 5px 8px; border-radius: 4px;
  font-size: 11px; line-height: 1.35; white-space: pre-wrap; word-break: break-word;
  background: var(--vscode-editorHoverWidget-background, #252526);
  color: var(--vscode-editorHoverWidget-foreground, var(--vscode-foreground));
  border: 1px solid var(--vscode-editorHoverWidget-border, rgba(128,128,128,0.45));
  box-shadow: 0 3px 10px rgba(0,0,0,0.35);
}
#yscb-tip.show { display: block; }
`,Vt=`
const SVG_PATHS = {
  "chevron": '<path d="M6 4l4 4-4 4" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>',
  "arrow-up": '<path d="M8 13V3M4.5 6.5L8 3l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>',
  "book": '<path d="M3 3.5A1.5 1.5 0 0 1 4.5 2H13v11.5H4.5A1.5 1.5 0 0 1 3 12V3.5z" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M6 2v11.5" stroke="currentColor" stroke-width="1.1"/>',
  "markdown": '<rect x="2" y="3.5" width="12" height="9" rx="1" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M4.2 10V6l1.8 2 1.8-2v4M11 6v4m0 0l-1.5-1.5M11 10l1.5-1.5" fill="none" stroke="currentColor" stroke-width="1.1" stroke-linecap="round" stroke-linejoin="round"/>',
  "file": '<path d="M4 2h5.5L12.5 5v9H4V2z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/><path d="M9.5 2v3h3" fill="none" stroke="currentColor" stroke-width="1.1"/>',
  "file-text": '<path d="M4 2h5.5L12.5 5v9H4V2z" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M6 7.5h4.5M6 10h4.5" stroke="currentColor" stroke-width="1.1"/>',
  "file-binary": '<path d="M4 2h5.5L12.5 5v9H4V2z" fill="none" stroke="currentColor" stroke-width="1.2"/><rect x="6" y="7" width="4" height="4" fill="none" stroke="currentColor" stroke-width="1"/>',
  "diff": '<path d="M5 4v4M3 6h4M3 11.5h4M9.5 4h3.5v8h-3.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>',
  "git-branch": '<circle cx="5" cy="4" r="1.4" fill="none" stroke="currentColor" stroke-width="1.2"/><circle cx="5" cy="12" r="1.4" fill="none" stroke="currentColor" stroke-width="1.2"/><circle cx="11" cy="6" r="1.4" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M5 5.4v5.2M11 7.4c0 2-1.5 3-6 3" fill="none" stroke="currentColor" stroke-width="1.2"/>',
  "folder": '<path d="M2.5 4a1 1 0 0 1 1-1h3l1.3 1.5H12.5a1 1 0 0 1 1 1V12a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1V4z" fill="none" stroke="currentColor" stroke-width="1.2"/>',
  "folder-library": '<path d="M2.5 4.5h11v8h-11zM4 2.5h8" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/>',
  "inbox": '<path d="M2.5 9.5L4 3.5h8l1.5 6v3h-11v-3z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/><path d="M2.5 9.5h3l1 1.5h3l1-1.5h3" fill="none" stroke="currentColor" stroke-width="1.1"/>',
  "list-ordered": '<path d="M6 4h7M6 8h7M6 12h7M3 4h1M3 8h1M3 12h1" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>',
  "checklist": '<path d="M2.5 5l1.2 1.2L6 3.8M2.5 10.5l1.2 1.2L6 9.3M8 5h5.5M8 10.5h5.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>',
  "milestone": '<path d="M3 3h8l2 2.5-2 2.5H3V3zM3 8v5.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/>',
  "cloud": '<path d="M4.5 12h7a2.5 2.5 0 0 0 .4-4.96A3.8 3.8 0 0 0 4.6 6.2 2.7 2.7 0 0 0 4.5 12z" fill="none" stroke="currentColor" stroke-width="1.2"/>',
  "cloud-upload": '<path d="M4.5 11.5h7a2.4 2.4 0 0 0 .4-4.76A3.7 3.7 0 0 0 4.6 5.9 2.6 2.6 0 0 0 4.5 11.5z" fill="none" stroke="currentColor" stroke-width="1.1"/><path d="M8 13.5V8.5M6.2 10.3L8 8.5l1.8 1.8" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>',
  "error": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M6 6l4 4M10 6l-4 4" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>',
  "warning": '<path d="M8 2.5l5.8 10.5H2.2L8 2.5z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/><path d="M8 6.5v3M8 11.2v.6" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>',
  "info": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M8 7.2v3.5M8 5.2v.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>',
  "play-circle": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M6.8 5.6L10.6 8l-3.8 2.4V5.6z" fill="currentColor"/>',
  "pass-filled": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M5.5 8.1l1.7 1.7 3.5-3.6" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>',
  "debug-pause": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M6.5 5.8v4.4M9.5 5.8v4.4" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>',
  "lock": '<rect x="3.5" y="7" width="9" height="6.5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M5.5 7V5.2a2.5 2.5 0 0 1 5 0V7" fill="none" stroke="currentColor" stroke-width="1.2"/>',
  "circle-outline": '<circle cx="8" cy="8" r="5" fill="none" stroke="currentColor" stroke-width="1.2"/>',
  "gear": '<circle cx="8" cy="8" r="2.2" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M8 2.5v1.6M8 11.9v1.6M2.5 8h1.6M11.9 8h1.6M4.1 4.1l1.1 1.1M10.8 10.8l1.1 1.1M11.9 4.1l-1.1 1.1M5.2 10.8l-1.1 1.1" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>',
  "clock": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M8 5v3.2l2.2 1.3" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>',
  "dot": '<circle cx="8" cy="8" r="3" fill="currentColor"/>',
  "ellipsis": '<circle cx="4" cy="8" r="1" fill="currentColor"/><circle cx="8" cy="8" r="1" fill="currentColor"/><circle cx="12" cy="8" r="1" fill="currentColor"/>'
};
function svgIcon(name, color) {
  const pathStr = SVG_PATHS[name] || SVG_PATHS["file"];
  const cls = color ? " tone-" + esc(color) : "";
  return '<span class="row-ico' + cls + '"><svg viewBox="0 0 16 16" aria-hidden="true">' + pathStr + '</svg></span>';
}
function chevSvg() {
  return '<span class="chev"><svg viewBox="0 0 16 16" width="11" height="11" aria-hidden="true">' + SVG_PATHS["chevron"] + '</svg></span>';
}
function barSvg(pct, tone, cls) {
  const w = Math.max(0, Math.min(100, Number(pct) || 0));
  const fCls = tone ? "bar-fg tone-" + esc(tone) : "bar-fg";
  return '<svg class="' + (cls || "bar-svg") + '" viewBox="0 0 100 4" preserveAspectRatio="none" aria-hidden="true">'
    + '<rect x="0" y="0" width="100" height="4" rx="2" class="bar-bg"/>'
    + (w > 0 ? '<rect x="0" y="0" width="' + w + '" height="4" rx="2" class="' + fCls + '"/>' : '')
    + '</svg>';
}
function badgeHtml(text, tone) {
  return '<span class="badge' + (tone ? ' tone-' + esc(tone) : '') + '">' + esc(text) + '<span class="dot"></span></span>';
}
`,jo=`
let tipEl = null;
let tipTimer = null;
let tipTarget = null;
function ensureTip() {
  if (!tipEl) {
    tipEl = document.createElement("div");
    tipEl.id = "yscb-tip";
    document.body.appendChild(tipEl);
  }
  return tipEl;
}
function hideTip() {
  if (tipTimer !== null) { clearTimeout(tipTimer); tipTimer = null; }
  tipTarget = null;
  if (tipEl) tipEl.classList.remove("show");
}
function showTipFor(el) {
  const txt = el.getAttribute("data-tip");
  if (!txt) { hideTip(); return; }
  const t = ensureTip();
  t.textContent = txt;
  t.classList.add("show");
  const rect = el.getBoundingClientRect();
  const tw = t.offsetWidth;
  const th = t.offsetHeight;
  let left = Math.max(6, Math.min(rect.left, window.innerWidth - tw - 6));
  let top = rect.bottom + 4;
  if (top + th > window.innerHeight - 4) top = Math.max(4, rect.top - th - 4);
  t.style.left = left + "px";
  t.style.top = top + "px";
}
document.addEventListener("mouseover", (e) => {
  const el = e.target && e.target.closest ? e.target.closest("[data-tip]") : null;
  if (!el) { hideTip(); return; }
  if (el === tipTarget) return;
  hideTip();
  tipTarget = el;
  tipTimer = setTimeout(() => {
    tipTimer = null;
    if (tipTarget === el && document.contains(el)) showTipFor(el);
  }, 450);
});
document.addEventListener("mouseout", (e) => {
  const rel = e.relatedTarget;
  if (!rel || !rel.closest || rel.closest("[data-tip]") !== tipTarget) hideTip();
});
document.addEventListener("scroll", hideTip, true);
`;function Wn(t){return`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${t}'; script-src 'nonce-${t}';">
<style nonce="${t}">${Ft}</style>
</head>
<body>
<div id="root"><div class="empty-msg">Loading Daemon status…</div></div>
<script nonce="${t}">
const vscode = acquireVsCodeApi();
function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
${Vt}
${jo}
function renderDaemon(p) {
  const wasTipShown = Boolean(tipEl && tipEl.classList.contains("show"));
  const root = document.getElementById("root");
  const leftMeta = p.online
    ? (p.pidPort + ' · ' + p.uptimeValue)
    : '- · -';
  let html = '<div class="card">'
    + '<div class="hero-top">'
    + '<span class="mono-sub">' + esc(leftMeta) + '</span>'
    + badgeHtml(p.badgeText, p.badgeTone)
    + '</div>'
    + '<div class="kpi-grid">'
    + '<div class="kpi"><div class="kpi-top"><span class="kpi-lbl">MEM</span><span class="kpi-sub">' + esc(p.memorySub) + '</span></div><div class="kpi-val' + (p.online ? '' : ' tone-muted') + '">' + esc(p.memoryValue) + '</div></div>'
    + '<div class="kpi"><div class="kpi-top"><span class="kpi-lbl">HEALTH</span><span class="kpi-sub">' + esc(p.healthSub) + '</span></div><div class="kpi-val-row"><span class="kpi-val' + (p.healthTone ? ' tone-' + esc(p.healthTone) : '') + '">' + esc(p.healthValue) + '</span><span class="kpi-sub">' + esc(p.tasksValue + 'T') + '</span></div></div>'
    + '</div></div>';

  const countSuffix = p.inFlightTask ? ('| ' + p.inFlightCount) : String(p.inFlightCount);
  html += '<div class="section-box" data-tip="' + esc(p.inFlightTooltip) + '">'
    + '<div class="if-inline">'
    + '<span class="if-hdr">In-Flight</span>'
    + '<span class="if-task">' + esc(p.inFlightTask) + '</span>'
    + '<span class="if-num">' + esc(countSuffix) + '</span>'
    + '</div></div>';
  root.innerHTML = html;
  if (wasTipShown) {
    const box = root.querySelector("[data-tip]");
    if (box) { tipTarget = box; showTipFor(box); } else hideTip();
  } else {
    hideTip();
  }
}
window.addEventListener("message", (ev) => {
  const msg = ev.data;
  if (msg && msg.type === "daemonState" && msg.payload) renderDaemon(msg.payload);
});
document.documentElement.addEventListener("mouseenter", () => {
  vscode.postMessage({ type: "hover", active: true });
});
document.documentElement.addEventListener("mouseleave", (e) => {
  vscode.postMessage({ type: "hover", active: false, towardHeader: e.clientY <= 8 });
});
vscode.postMessage({ type: "ready" });
</script>
</body>
</html>`}function Gn(t){return`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${t}'; script-src 'nonce-${t}';">
<style nonce="${t}">${Ft}</style>
</head>
<body>
<div id="root"><div class="empty-msg">Loading Daemon profiling…</div></div>
<script nonce="${t}">
const vscode = acquireVsCodeApi();
const openState = new Map();
function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
${Vt}
function fmtMs(ms) {
  const n = Number(ms) || 0;
  if (n >= 10000) return (n / 1000).toFixed(1) + "s";
  if (n >= 1000) return (n / 1000).toFixed(2) + "s";
  return Math.round(n) + "ms";
}
function snapshotOpenDetails() {
  document.querySelectorAll("details[data-key]").forEach((el) => {
    openState.set(el.getAttribute("data-key"), el.open);
  });
}
function isOpen(key, defVal) {
  return openState.has(key) ? openState.get(key) : defVal;
}
function renderProfiling(p) {
  const prevScroll = document.documentElement.scrollTop;
  snapshotOpenDetails();
  const root = document.getElementById("root");
  let html = "";

  if (p.online) {
    const wsSummary = p.workers.length + 'w · ' + p.schedules.length + 's';
    html += '<details data-key="ws"' + (isOpen("ws", true) ? " open" : "") + '>'
      + '<summary>' + chevSvg() + '<span>Workers &amp; Schedules</span><span class="muted ml-auto tabnum">' + esc(wsSummary) + '</span></summary>'
      + '<div class="drawer-body">';
    if (p.workers.length === 0 && p.schedules.length === 0) {
      html += '<div class="muted">None active</div>';
    } else {
      for (const w of p.workers) {
        html += '<div class="row"><span class="row-left">' + svgIcon("gear", "muted") + '<span class="row-lbl">' + esc(w.group) + '</span></span><span class="row-desc">' + esc(w.meta) + '</span></div>';
      }
      for (const s of p.schedules) {
        html += '<div class="row"><span class="row-left">' + svgIcon("clock", s.enabled ? "green" : "muted") + '<span class="row-lbl">' + esc(s.taskId) + '</span></span><span class="row-desc">' + esc(s.meta) + '</span></div>';
      }
    }
    html += '</div></details>';

    html += '<details data-key="perf"' + (isOpen("perf", true) ? " open" : "") + '>'
      + '<summary>' + chevSvg() + '<span>Perf Timings</span><span class="muted ml-auto tabnum">Top ' + p.perfRows.length + '</span></summary>'
      + '<div class="drawer-body">';
    if (p.perfRows.length === 0) {
      html += '<div class="muted">No traces yet</div>';
    } else {
      const maxMs = Math.max(1, ...p.perfRows.map((r) => r.avgMs || 0));
      for (const r of p.perfRows) {
        const pct = Math.max(4, Math.round(((r.avgMs || 0) / maxMs) * 100));
        const clickable = r.sourceUri ? ' clickable" data-open-uri="' + esc(r.sourceUri) : '"';
        const valText = fmtMs(r.avgMs);
        html += '<div class="perf-row' + clickable + '">'
          + '<span class="row-lbl">' + esc(r.taskId) + '</span>'
          + barSvg(pct, "blue", "perf-bar-svg")
          + '<span class="perf-val">' + esc(valText) + '</span></div>';
      }
    }
    html += '</div></details>';

    html += '<details data-key="alerts"' + (isOpen("alerts", false) ? " open" : "") + '>'
      + '<summary>' + chevSvg() + '<span>Diagnostics &amp; Locks</span><span class="muted ml-auto tabnum">' + p.alerts.length + '</span></summary>'
      + '<div class="drawer-body">';
    if (p.alerts.length === 0) {
      html += '<div class="muted">All clear</div>';
    } else {
      for (const al of p.alerts) {
        html += '<div class="row"><span class="row-left">'
          + svgIcon(al.icon || "info", al.tone)
          + '<span class="row-lbl">' + esc(al.text) + '</span></span></div>';
      }
    }
    html += '</div></details>';
  }

  html += '<details data-key="logs"' + (isOpen("logs", !p.online) ? " open" : "") + '>'
    + '<summary>' + chevSvg() + '<span>Logs &amp; URI Spaces</span><span class="muted ml-auto tabnum">' + p.uriSpaces.length + '</span></summary>'
    + '<div class="drawer-body">'
    + '<div class="mt-3 mb-3">'
    + (p.logs.latestDaemonLogUri ? '<button class="pill-btn" data-open-uri="' + esc(p.logs.latestDaemonLogUri) + '">Daemon Log</button>' : '<span class="muted">No Daemon Log </span>')
    + (p.logs.latestPerfLogUri ? '<button class="pill-btn" data-open-uri="' + esc(p.logs.latestPerfLogUri) + '">Perf Trace</button>' : '')
    + '</div>';
  for (const sp of p.uriSpaces) {
    html += '<div class="row"><span class="row-lbl mono-sub">' + esc(sp.scheme) + '://</span><span class="row-desc">' + esc(sp.rel) + '</span></div>';
  }
  html += '</div></details>';
  root.innerHTML = html;
  document.documentElement.scrollTop = prevScroll;
}
document.addEventListener("click", (e) => {
  const el = e.target && e.target.closest ? e.target.closest("[data-open-uri]") : null;
  if (el) {
    const uri = el.getAttribute("data-open-uri");
    if (uri) vscode.postMessage({ type: "openUri", uri });
  }
});
window.addEventListener("message", (ev) => {
  const msg = ev.data;
  if (msg && msg.type === "daemonState" && msg.payload) renderProfiling(msg.payload);
});
vscode.postMessage({ type: "ready" });
</script>
</body>
</html>`}function Un(t,e){let n=new Map;t&&(n.set("__header__",{id:"__header__",label:t.title,command:t.command??null,resource_uri:t.resource_uri??null,resource_kind:t.resource_kind??"",action_ids:t.action_ids??[],action_args:t.action_args??{}}),t.breadcrumb_label&&n.set("__breadcrumb__",{id:"__breadcrumb__",label:t.breadcrumb_label,command:t.breadcrumb_command??null,resource_uri:t.breadcrumb_resource_uri??t.breadcrumb_command?.target_uri??null,resource_kind:"file"}));let s=r=>{for(let a of r)n.set(a.id,a),Array.isArray(a.children)&&a.children.length>0&&s(a.children)};return s(e),n}function Hn(t,e){return`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${t}'; script-src 'nonce-${t}';">
<style nonce="${t}">${Ft}</style>
</head>
<body>
<div id="root"><div class="empty-msg">Loading…</div></div>
<script nonce="${t}">
const vscode = acquireVsCodeApi();
const openState = new Map();
function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
${Vt}
function ctxAttr(ctxObj) {
  if (!ctxObj) return "";
  return " data-vscode-context='" + JSON.stringify(ctxObj).replace(/'/g, "&#39;") + "'";
}
function snapshotOpenDetails() {
  document.querySelectorAll("details[data-key]").forEach((el) => {
    openState.set(el.getAttribute("data-key"), el.open);
  });
}
function isOpen(key, defVal) {
  return openState.has(key) ? openState.get(key) : Boolean(defVal);
}
function renderNodes(nodes, ctxMap, topLevel, hasAnyGroup) {
  let html = "";
  let hadPrevFlat = false;
  let sepEmitted = false;
  for (const n of nodes || []) {
    const hasKids = Array.isArray(n.children) && n.children.length > 0;
    const cAttr = ctxAttr(ctxMap[n.id]);
    if (hasKids) {
      if (topLevel && hasAnyGroup && hadPrevFlat && !sepEmitted) {
        html += '<div class="section-sep"></div>';
        sepEmitted = true;
      }
      const openFlag = isOpen(n.id, n.expanded) ? " open" : "";
      html += '<details data-key="' + esc(n.id) + '"' + openFlag + '>'
        + '<summary' + cAttr + '>'
        + chevSvg()
        + (n.icon ? svgIcon(n.icon, n.icon_color) : '')
        + '<span class="row-lbl">' + esc(n.label) + '</span>'
        + (n.description ? '<span class="row-desc ml-auto">' + esc(n.description) + '</span>' : '')
        + '</summary>'
        + '<div class="drawer-body">' + renderNodes(n.children, ctxMap, false, false) + '</div>'
        + '</details>';
    } else if (topLevel && !hasAnyGroup) {
      const clickAttr = n.command ? ' data-click-node="' + esc(n.id) + '"' : '';
      const valCls = n.icon_color ? 'if-val tone-' + esc(n.icon_color) : 'if-val muted';
      html += '<div class="section-box' + (n.command ? ' clickable' : '') + '"' + clickAttr + cAttr + '>'
        + '<div class="if-inline">'
        + '<span class="if-hdr">' + esc(n.label) + '</span>'
        + '<span class="' + valCls + '">' + esc(n.description || "") + '</span>'
        + '</div></div>';
    } else {
      if (topLevel && hasAnyGroup) hadPrevFlat = true;
      const clickAttr = n.command ? ' data-click-node="' + esc(n.id) + '"' : '';
      const cls = 'row' + (topLevel && hasAnyGroup ? ' flat-row' : '') + (n.command ? ' clickable' : '');
      html += '<div class="' + cls + '"' + clickAttr + cAttr + '>'
        + '<span class="row-left">' + (n.icon ? svgIcon(n.icon, n.icon_color) : '') + '<span class="row-lbl">' + esc(n.label) + '</span></span>'
        + (n.description ? '<span class="row-desc">' + esc(n.description) + '</span>' : '')
        + '</div>';
    }
  }
  return html;
}
function renderView(state) {
  const prevScroll = document.documentElement.scrollTop;
  snapshotOpenDetails();
  const root = document.getElementById("root");
  const hc = state.header_card;
  const nodes = state.nodes || [];
  const ctxMap = state.context_map || {};
  const hasAnyGroup = nodes.some((n) => Array.isArray(n.children) && n.children.length > 0);
  let html = "";
  if (hc) {
    const cleanTitle = String(hc.title || "");
    const cleanBc = String(hc.breadcrumb_label || "");
    const hasProg = typeof hc.progress_done === "number" && typeof hc.progress_total === "number" && hc.progress_total > 0;
    const alignWithIco = Boolean(cleanBc) || hasProg;
    const cardClick = hc.command ? ' data-click-node="__header__"' : '';
    const hdrCtx = ctxAttr(ctxMap["__header__"]);
    if (cleanBc) {
      const bcClick = hc.breadcrumb_command ? ' data-click-node="__breadcrumb__"' : '';
      html += '<div class="card">'
        + '<div class="card-top-row">'
        + '<div class="breadcrumb"' + bcClick + ctxAttr(ctxMap["__breadcrumb__"]) + '>'
        + svgIcon("arrow-up", "muted") + '<span class="bc-txt">' + esc(cleanBc) + '</span></div>'
        + (hc.badge ? badgeHtml(hc.badge, hc.badge_tone) : '')
        + '</div>'
        + '<div class="' + (hc.command ? 'clickable' : '') + '"' + cardClick + hdrCtx + '>'
        + '<div class="title-line with-ico">'
        + svgIcon("dot", "muted") + '<span class="title-txt">' + esc(cleanTitle) + '</span></div>';
    } else if (alignWithIco) {
      html += '<div class="card' + (hc.command ? ' clickable' : '') + '"' + cardClick + hdrCtx + '>'
        + '<div class="card-top-row">'
        + '<div class="title-line inline-title with-ico">'
        + svgIcon("dot", "muted") + '<span class="title-txt">' + esc(cleanTitle) + '</span></div>'
        + (hc.badge ? badgeHtml(hc.badge, hc.badge_tone) : '')
        + '</div>';
    } else {
      html += '<div class="card' + (hc.command ? ' clickable' : '') + '"' + cardClick + hdrCtx + '>'
        + '<div class="card-top-row">'
        + '<div class="title-line inline-title">'
        + esc(cleanTitle) + '</div>'
        + (hc.badge ? badgeHtml(hc.badge, hc.badge_tone) : '')
        + '</div>';
    }
    if (hc.subtitle) {
      html += '<div class="subtitle-line">' + esc(hc.subtitle) + '</div>';
    }
    if (hasProg) {
      html += '<div class="prog-row aligned">'
        + '<span class="mono-sub prog-lbl">' + esc(hc.progress_label || "") + '</span>'
        + '<span class="mono-sub prog-cnt">' + hc.progress_done + ' / ' + hc.progress_total + '</span>'
        + '</div>';
    }
    if (hc.alert_text) {
      html += '<div class="alert-bar' + (hc.alert_tone ? ' tone-' + esc(hc.alert_tone) : '') + '">' + esc(hc.alert_text) + '</div>';
    }
    if (Array.isArray(hc.metrics) && hc.metrics.length > 0) {
      html += '<div class="kpi-grid">';
      for (const m of hc.metrics) {
        const mTone = m.tone ? ' tone-' + esc(m.tone) : '';
        html += '<div class="kpi">'
          + '<div class="kpi-top"><span class="kpi-lbl">' + esc(m.label) + '</span>'
          + (m.subtext ? '<span class="kpi-sub">' + esc(m.subtext) + '</span>' : '')
          + '</div>'
          + '<div class="kpi-val' + mTone + '">' + esc(m.value) + '</div>'
          + '</div>';
      }
      html += '</div>';
    }
    if (cleanBc) {
      html += '</div>';
    }
    html += '</div>';
  }
  if (nodes.length > 0) {
    html += renderNodes(nodes, ctxMap, true, hasAnyGroup);
  } else if (!hc && state.empty_message) {
    html += '<div class="empty-msg">' + esc(state.empty_message) + '</div>';
  }
  root.innerHTML = html;
  document.documentElement.scrollTop = prevScroll;
}
document.addEventListener("click", (e) => {
  const el = e.target && e.target.closest ? e.target.closest("[data-click-node]") : null;
  if (el) {
    const nodeId = el.getAttribute("data-click-node");
    if (nodeId) vscode.postMessage({ type: "clickNode", nodeId });
  }
});
window.addEventListener("message", (ev) => {
  const msg = ev.data;
  if (msg && msg.type === "viewState" && msg.payload) renderView(msg.payload);
});
vscode.postMessage({ type: "ready" });
</script>
</body>
</html>`}var zn=Y(require("node:crypto"));function Bo(t){return["--cold","--json","config","inspect","--",t]}function Fo(t,e,n,s){return["--cold","--json","config","set",...s?["--local"]:[],"--",t,e,JSON.stringify(n)]}function Vo(t,e){return["--cold","--json","config","unset","--local","--",t,e]}function Ie(t,e,n,s){if(!t||typeof t!="object"||Array.isArray(t)||n>16)return!1;let r=t;if(r.writeOnly===!0||r["x-yscb-secret"]===!0)return!0;if(typeof r.$ref=="string"){let a=r.$ref;if(!s.has(a)){let l=/^#\/(?:\$defs|definitions)\/(.+)$/.exec(a),d=e.$defs??e.definitions;if(l&&d&&typeof d=="object"&&Object.prototype.hasOwnProperty.call(d,l[1])){let p=new Set(s);if(p.add(a),Ie(d[l[1]],e,n+1,p))return!0}}}for(let a of["properties","patternProperties"]){let l=r[a];if(l&&typeof l=="object"&&!Array.isArray(l)){for(let d of Object.values(l))if(Ie(d,e,n+1,s))return!0}}for(let a of["additionalProperties","items"]){let l=r[a];if(l&&typeof l=="object"){if(Array.isArray(l)){for(let d of l)if(Ie(d,e,n+1,s))return!0}else if(Ie(l,e,n+1,s))return!0}}for(let a of["anyOf","oneOf","allOf"]){let l=r[a];if(Array.isArray(l)){for(let d of l)if(Ie(d,e,n+1,s))return!0}}return!1}function Yn(t,e){if(!t||typeof t!="object")return!1;let n=t.properties;return!n||typeof n!="object"||Array.isArray(n)||!Object.prototype.hasOwnProperty.call(n,e)?!1:Ie(n[e],t,0,new Set)}async function Jt(t){if(t.rpc.getState()==="ONLINE"){let s=await t.rpc.callTask("core.config.inspect",{module:t.modId},{priority:"background",allowConditional:!1}),r=ve(s),a=We(r,"data")??r;if(a)return{mode:"online",data:a}}if(t.loadLocalWhileSleeping){let s=await t.headless.run(Bo(t.modId),!1),r=JSON.parse(s.stdout);if("ok"in r&&r.ok!==!0){let d=r.error,p=typeof d?.message=="string"?d.message:"Cold config inspect failed.";throw new Error(p)}let a=r.value&&typeof r.value=="object"&&!Array.isArray(r.value)?r.value:void 0;return{mode:"cold_local",data:a?.data??a??r.data??r}}let{schema:e,projectLayer:n}=Dn(t.realProjectRoot,t.realYscbRoot,t.modId);return{mode:"offline",data:{module:t.modId,effective:n,schema:e,project_layer:n,local_layer:void 0,configured_local_secrets:void 0}}}async function Wt(t){if(t.isSecret){if(t.typedValue===""||t.typedValue===null)return{skipped:!0,transport:"none"};t.rpc.getState()!=="ONLINE"&&(t.onStatus?.("Starting daemon to store secret securely..."),await t.headless.run(["--json","daemon","start"],!1),await t.rpc.waitForOnline(t.wakeTimeoutMs??1e4))}if(t.isSecret||t.rpc.getState()==="ONLINE"){let e=await t.rpc.callTask("core.config.set",{module:t.modId,key:t.key,value:JSON.stringify(t.typedValue),local:t.isSecret||t.local},{priority:"foreground",allowConditional:!0});return ve(e),{transport:"rpc"}}return await t.headless.run(Fo(t.modId,t.key,t.typedValue,t.local),!1),{transport:"cold_cli"}}async function Gt(t){if(t.rpc.getState()==="ONLINE"){let e=await t.rpc.callTask("core.config.unset",{module:t.modId,key:t.key,local:!0},{priority:"foreground",allowConditional:!0});return ve(e),{transport:"rpc"}}return await t.headless.run(Vo(t.modId,t.key),!1),{transport:"cold_cli"}}function Ge(){return zn.randomBytes(16).toString("base64url")}function qn(t,e,n){let s=JSON.stringify(n).replace(/</g,"\\u003c").replace(/>/g,"\\u003e"),r=e.replace(/[<>&"']/g,"");return`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-${t}'; style-src 'nonce-${t}';" />
<title>YSCB Config: ${r}</title>
<style nonce="${t}">
*{box-sizing:border-box;}
body{font-family:var(--vscode-font-family);font-size:var(--vscode-font-size,13px);color:var(--vscode-foreground);background:var(--vscode-editor-background);margin:0;padding:0 20px 32px;max-width:860px;}
.topbar{position:sticky;top:0;z-index:10;background:var(--vscode-editor-background);padding:16px 0 10px;border-bottom:1px solid var(--vscode-panel-border);}
.title-row{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:10px;}
.title-left{display:flex;align-items:center;gap:10px;}
.title-left h2{margin:0;font-size:16px;font-weight:600;letter-spacing:-0.01em;}
.pill{display:inline-flex;align-items:center;padding:2px 8px;border-radius:10px;font-size:11px;font-weight:500;background:var(--vscode-badge-background);color:var(--vscode-badge-foreground);}
.pill.ok{background:rgba(46,160,67,0.18);color:var(--vscode-testing-iconPassed,#3fb950);}
.pill.local{background:rgba(56,139,253,0.18);color:var(--vscode-textLink-foreground,#58a6ff);}
.pill.secret{background:rgba(210,153,34,0.2);color:var(--vscode-list-warningForeground,#d29922);}
.nav-row{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;}
.tabs{display:flex;gap:4px;}
.tab{background:transparent;color:var(--vscode-descriptionForeground);border:none;border-bottom:2px solid transparent;padding:6px 12px;cursor:pointer;font-size:12px;font-weight:500;}
.tab:hover{color:var(--vscode-foreground);}
.tab.active{color:var(--vscode-foreground);border-bottom-color:var(--vscode-focusBorder);}
.search{background:var(--vscode-input-background);color:var(--vscode-input-foreground);border:1px solid var(--vscode-input-border,transparent);border-radius:3px;padding:5px 10px;min-width:220px;font-size:12px;outline:none;}
.search:focus{border-color:var(--vscode-focusBorder);}
#status{min-height:18px;margin:8px 0 4px;font-size:12px;color:var(--vscode-descriptionForeground);}
#status.err{color:var(--vscode-errorForeground,#f85149);}
.row{padding:12px 14px;margin:2px 0;border-left:2px solid transparent;border-radius:3px;transition:background .1s ease;}
.row:hover{background:var(--vscode-list-hoverBackground,rgba(255,255,255,0.03));}
.row.overridden{border-left-color:var(--vscode-settings-modifiedItemIndicator,var(--vscode-focusBorder));}
.row-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:4px;}
.key-wrap{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
.key-name{font-weight:600;font-family:var(--vscode-editor-font-family,monospace);font-size:13px;}
.type-tag{font-size:10px;padding:1px 6px;border-radius:3px;background:var(--vscode-textBlockQuote-background,rgba(127,127,127,0.15));color:var(--vscode-descriptionForeground);font-family:var(--vscode-editor-font-family,monospace);}
.desc{font-size:12px;color:var(--vscode-descriptionForeground);margin:2px 0 8px;line-height:1.45;}
.provenance{font-size:11px;color:var(--vscode-descriptionForeground);margin-top:6px;opacity:0.85;}
.ctrl{display:flex;gap:8px;align-items:center;flex-wrap:wrap;}
.actions{display:flex;gap:6px;align-items:center;}
input[type=text],input[type=number],input[type=password],select,textarea{background:var(--vscode-input-background);color:var(--vscode-input-foreground);border:1px solid var(--vscode-input-border,rgba(128,128,128,0.3));border-radius:3px;padding:5px 8px;font-size:12px;outline:none;}
input:focus,select:focus,textarea:focus{border-color:var(--vscode-focusBorder);}
input[type=text],input[type=password]{min-width:280px;flex:1;max-width:460px;}
input[type=number]{width:140px;}
textarea{width:100%;max-width:540px;min-height:66px;font-family:var(--vscode-editor-font-family,monospace);resize:vertical;}
button{background:var(--vscode-button-background);color:var(--vscode-button-foreground);border:none;border-radius:3px;padding:5px 11px;font-size:12px;cursor:pointer;}
button:hover{background:var(--vscode-button-hoverBackground);}
button.sec{background:var(--vscode-button-secondaryBackground);color:var(--vscode-button-secondaryForeground);}
button.sec:hover{background:var(--vscode-button-secondaryHoverBackground);}
button.ghost{background:transparent;color:var(--vscode-descriptionForeground);padding:4px 8px;}
button.ghost:hover{color:var(--vscode-foreground);background:var(--vscode-toolbar-hoverBackground,rgba(128,128,128,0.15));}
button:disabled{opacity:0.45;cursor:default;}
.switch{display:inline-flex;align-items:center;gap:8px;cursor:pointer;user-select:none;font-size:12px;}
.switch input{appearance:none;width:32px;height:18px;border-radius:9px;background:rgba(128,128,128,0.4);position:relative;cursor:pointer;margin:0;transition:background .15s;}
.switch input::after{content:"";position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:#fff;transition:transform .15s;}
.switch input:checked{background:var(--vscode-button-background,#0078d4);}
.switch input:checked::after{transform:translateX(14px);}
.chips-wrap{display:flex;flex-direction:column;gap:6px;width:100%;max-width:540px;}
.chips{display:flex;flex-wrap:wrap;gap:6px;}
.chip{display:inline-flex;align-items:center;gap:5px;padding:2px 8px;border-radius:12px;font-size:12px;font-family:var(--vscode-editor-font-family,monospace);background:var(--vscode-badge-background);color:var(--vscode-badge-foreground);}
.chip button{background:transparent;color:inherit;padding:0 2px;font-size:13px;line-height:1;opacity:0.75;}
.chip button:hover{opacity:1;background:transparent;}
.chip-add{display:flex;gap:6px;align-items:center;}
.chip-add input{min-width:180px;max-width:260px;}
.empty{padding:24px 12px;color:var(--vscode-descriptionForeground);font-size:12px;text-align:center;}
</style>
</head>
<body>
<div class="topbar">
  <div class="title-row">
    <div class="title-left">
      <h2>${r}</h2>
      <span id="modePill" class="pill"></span>
    </div>
    <button id="loadLocal" class="sec">Load Local Layer</button>
  </div>
  <div class="nav-row">
    <div class="tabs">
      <button id="tabProject" class="tab active" type="button">Project</button>
      <button id="tabLocal" class="tab" type="button">Local Overrides</button>
    </div>
    <input id="searchBox" class="search" type="search" placeholder="Filter settings..." />
  </div>
</div>
<div id="status"></div>
<div id="fields"></div>
<script nonce="${t}">
const vscode = acquireVsCodeApi();
let state = ${s};
let activeScope = "project";
let filterText = "";
const statusEl = document.getElementById("status");
const fieldsEl = document.getElementById("fields");
const modePill = document.getElementById("modePill");
const loadLocalBtn = document.getElementById("loadLocal");
const tabProject = document.getElementById("tabProject");
const tabLocal = document.getElementById("tabLocal");
const searchBox = document.getElementById("searchBox");

function setStatus(msg, isErr = false) {
  statusEl.textContent = msg || "";
  statusEl.className = isErr ? "err" : "";
}
loadLocalBtn.addEventListener("click", () => {
  setStatus("Loading local layer (--cold)...");
  vscode.postMessage({ type: "loadLocal" });
});
tabProject.addEventListener("click", () => { activeScope = "project"; render(); });
tabLocal.addEventListener("click", () => { activeScope = "local"; render(); });
searchBox.addEventListener("input", () => { filterText = (searchBox.value || "").trim().toLowerCase(); render(); });

function resolveSchema(sc, rootSchema, depth) {
  let cur = sc;
  let hops = depth || 0;
  const defs = (rootSchema && (rootSchema.$defs || rootSchema.definitions)) || {};
  while (cur && typeof cur.$ref === "string" && hops < 8) {
    const m = /^#/(?:$defs|definitions)/(.+)$/.exec(cur.$ref);
    if (!m || !Object.prototype.hasOwnProperty.call(defs, m[1])) break;
    cur = Object.assign({}, defs[m[1]], cur, { $ref: undefined });
    hops += 1;
  }
  return cur || {};
}
function unwrapNullableSchema(sc, rootSchema) {
  const branches = Array.isArray(sc && sc.anyOf) ? sc.anyOf : (Array.isArray(sc && sc.oneOf) ? sc.oneOf : null);
  if (!branches) return { sc, nullable: false };
  let hasNull = false;
  const nonNull = [];
  for (const b of branches) {
    const rb = resolveSchema(b, rootSchema, 0);
    if (rb && rb.type === "null") hasNull = true;
    else nonNull.push(rb);
  }
  if (hasNull && nonNull.length === 1) {
    const merged = Object.assign({}, nonNull[0], {
      description: sc.description !== undefined ? sc.description : nonNull[0].description,
      default: sc.default !== undefined ? sc.default : nonNull[0].default,
      writeOnly: sc.writeOnly === true || nonNull[0].writeOnly === true,
      "x-yscb-secret": sc["x-yscb-secret"] === true || nonNull[0]["x-yscb-secret"] === true,
    });
    return { sc: merged, nullable: true };
  }
  return { sc, nullable: hasNull };
}
function isDirectSecret(sc, rootSchema, depth, seen) {
  if (!sc || typeof sc !== "object" || depth > 16) return false;
  if (sc.writeOnly === true || sc["x-yscb-secret"] === true) return true;
  const defs = (rootSchema && (rootSchema.$defs || rootSchema.definitions)) || {};
  if (typeof sc.$ref === "string" && !seen[sc.$ref]) {
    const m = /^#/(?:$defs|definitions)/(.+)$/.exec(sc.$ref);
    if (m && Object.prototype.hasOwnProperty.call(defs, m[1])) {
      const next = Object.assign({}, seen, { [sc.$ref]: true });
      if (isDirectSecret(defs[m[1]], rootSchema, depth + 1, next)) return true;
    }
  }
  for (const k of ["anyOf", "oneOf", "allOf"]) {
    if (Array.isArray(sc[k])) {
      for (const b of sc[k]) { if (isDirectSecret(b, rootSchema, depth + 1, seen)) return true; }
    }
  }
  return false;
}
function schemaContainsSecret(sc, rootSchema, depth, seen) {
  if (!sc || typeof sc !== "object" || depth > 16) return false;
  if (sc.writeOnly === true || sc["x-yscb-secret"] === true) return true;
  const defs = (rootSchema && (rootSchema.$defs || rootSchema.definitions)) || {};
  if (typeof sc.$ref === "string" && !seen[sc.$ref]) {
    const m = /^#/(?:$defs|definitions)/(.+)$/.exec(sc.$ref);
    if (m && Object.prototype.hasOwnProperty.call(defs, m[1])) {
      const next = Object.assign({}, seen, { [sc.$ref]: true });
      if (schemaContainsSecret(defs[m[1]], rootSchema, depth + 1, next)) return true;
    }
  }
  for (const mk of ["properties", "patternProperties"]) {
    if (sc[mk] && typeof sc[mk] === "object") {
      for (const ch of Object.values(sc[mk])) { if (schemaContainsSecret(ch, rootSchema, depth + 1, seen)) return true; }
    }
  }
  for (const sk of ["additionalProperties", "items"]) {
    const sub = sc[sk];
    if (Array.isArray(sub)) {
      for (const ch of sub) { if (schemaContainsSecret(ch, rootSchema, depth + 1, seen)) return true; }
    } else if (sub && typeof sub === "object" && schemaContainsSecret(sub, rootSchema, depth + 1, seen)) {
      return true;
    }
  }
  for (const ck of ["anyOf", "oneOf", "allOf"]) {
    if (Array.isArray(sc[ck])) {
      for (const b of sc[ck]) { if (schemaContainsSecret(b, rootSchema, depth + 1, seen)) return true; }
    }
  }
  return false;
}
function inferType(sc, val) {
  if (sc && typeof sc.type === "string") return sc.type;
  if (sc && sc.properties && typeof sc.properties === "object") return "object";
  const sample = val !== undefined ? val : (sc ? sc.default : undefined);
  if (Array.isArray(sample)) return "array";
  if (typeof sample === "boolean") return "boolean";
  if (typeof sample === "number") return Number.isInteger(sample) ? "integer" : "number";
  if (sample && typeof sample === "object") return "object";
  return "string";
}
function isStringArray(sc, val) {
  if (sc && sc.type === "array" && sc.items && sc.items.type === "string") return true;
  return Array.isArray(val) && val.every((x) => typeof x === "string");
}

function render() {
  const mode = state.mode || "offline";
  modePill.textContent = mode === "online" ? "Online" : mode === "cold_local" ? "Offline + Local" : "Offline (Project only)";
  modePill.className = "pill" + (mode === "online" ? " ok" : "");
  loadLocalBtn.style.display = mode === "offline" ? "" : "none";

  const data = state.data || {};
  const schemaProps = (data.schema && data.schema.properties) || {};
  const eff = data.effective || {};
  const projLayer = data.project_layer || {};
  const localLayer = data.local_layer || {};
  const secrets = new Set(data.configured_local_secrets || []);
  const localOverrideCount = Object.keys(localLayer).length + secrets.size;

  tabProject.className = "tab" + (activeScope === "project" ? " active" : "");
  tabLocal.className = "tab" + (activeScope === "local" ? " active" : "");
  tabLocal.textContent = localOverrideCount > 0 ? "Local (" + localOverrideCount + ")" : "Local";

  const keys = Object.keys(schemaProps).length > 0 ? Object.keys(schemaProps) : Object.keys(eff).sort();
  fieldsEl.innerHTML = "";
  let rendered = 0;

  for (const key of keys) {
    const rawSc = resolveSchema(schemaProps[key] || {}, data.schema, 0);
    const unwrapped = unwrapNullableSchema(rawSc, data.schema);
    const sc = unwrapped.sc;
    const isNullable = unwrapped.nullable;
    const directSecret = isDirectSecret(rawSc, data.schema, 0, {});
    const containsNestedSecret = !directSecret && schemaContainsSecret(rawSc, data.schema, 0, {});
    const isSecret = directSecret || containsNestedSecret;
    const desc = typeof sc.description === "string" ? sc.description : "";
    if (filterText && !key.toLowerCase().includes(filterText) && !desc.toLowerCase().includes(filterText)) continue;
    rendered += 1;

    const hasProj = Object.prototype.hasOwnProperty.call(projLayer, key);
    const hasLocal = Object.prototype.hasOwnProperty.call(localLayer, key) || (isSecret && secrets.has(key));
    const hasEff = Object.prototype.hasOwnProperty.call(eff, key);
    const rawVal = activeScope === "local" && Object.prototype.hasOwnProperty.call(localLayer, key)
      ? localLayer[key]
      : (hasProj && activeScope === "project" ? projLayer[key] : (hasEff ? eff[key] : undefined));
    const currentVal = rawVal !== undefined ? rawVal : sc.default;
    const scType = inferType(sc, currentVal);

    const row = document.createElement("div");
    row.className = "row" + (hasLocal ? " overridden" : "");
    const head = document.createElement("div"); head.className = "row-head";
    const keyWrap = document.createElement("div"); keyWrap.className = "key-wrap";
    const nameEl = document.createElement("span"); nameEl.className = "key-name"; nameEl.textContent = key;
    const typeEl = document.createElement("span"); typeEl.className = "type-tag"; typeEl.textContent = directSecret ? "secret" : (isNullable ? scType + " | null" : scType);
    keyWrap.append(nameEl, typeEl);
    if (directSecret) {
      const sp = document.createElement("span"); sp.className = "pill secret"; sp.textContent = secrets.has(key) ? "Local Secret: Set" : "Not Set";
      keyWrap.appendChild(sp);
    } else if (containsNestedSecret) {
      const sp = document.createElement("span"); sp.className = "pill secret"; sp.textContent = "Contains Secret (Local RPC)";
      keyWrap.appendChild(sp);
    } else if (hasLocal) {
      const lp = document.createElement("span"); lp.className = "pill local"; lp.textContent = "Local Override";
      keyWrap.appendChild(lp);
    }
    const actions = document.createElement("div"); actions.className = "actions";
    const saveBtn = document.createElement("button");
    saveBtn.textContent = directSecret ? "Set Secret" : (containsNestedSecret ? "Save Local (RPC)" : (activeScope === "local" ? "Save Local" : "Save Project"));
    saveBtn.className = "sec";
    saveBtn.disabled = !directSecret;
    const markDirty = (dirty) => { saveBtn.disabled = !dirty; saveBtn.className = dirty ? "" : "sec"; };

    if (directSecret) {
      const clrBtn = document.createElement("button"); clrBtn.className = "ghost"; clrBtn.textContent = "Clear";
      clrBtn.disabled = !secrets.has(key);
      clrBtn.addEventListener("click", () => vscode.postMessage({ type: "clearSecret", key }));
      actions.appendChild(clrBtn);
    } else if (hasLocal) {
      const rstBtn = document.createElement("button"); rstBtn.className = "ghost"; rstBtn.textContent = "Reset Local";
      rstBtn.addEventListener("click", () => vscode.postMessage({ type: "unsetLocal", key }));
      actions.appendChild(rstBtn);
    }
    actions.appendChild(saveBtn);
    head.append(keyWrap, actions);
    row.appendChild(head);

    if (desc) { const d = document.createElement("div"); d.className = "desc"; d.textContent = desc; row.appendChild(d); }

    const ctrl = document.createElement("div"); ctrl.className = "ctrl";
    let getValue;
    if (directSecret) {
      const inp = document.createElement("input"); inp.type = "password"; inp.placeholder = "Enter new secret (stored via 127.0.0.1 RPC)";
      inp.addEventListener("input", () => markDirty(inp.value.length > 0));
      ctrl.appendChild(inp);
      getValue = () => inp.value;
    } else if (scType === "boolean") {
      const wrap = document.createElement("label"); wrap.className = "switch";
      const chk = document.createElement("input"); chk.type = "checkbox"; chk.checked = Boolean(currentVal);
      const txt = document.createElement("span"); txt.textContent = chk.checked ? "Enabled" : "Disabled";
      chk.addEventListener("change", () => { txt.textContent = chk.checked ? "Enabled" : "Disabled"; markDirty(chk.checked !== Boolean(currentVal)); });
      wrap.append(chk, txt); ctrl.appendChild(wrap);
      getValue = () => chk.checked;
    } else if (Array.isArray(sc.enum) && sc.enum.length > 0) {
      const sel = document.createElement("select");
      for (const opt of sc.enum) { const o = document.createElement("option"); o.value = String(opt); o.textContent = String(opt); if (currentVal === opt) o.selected = true; sel.appendChild(o); }
      const readSelected = () => (sel.selectedIndex >= 0 && sel.selectedIndex < sc.enum.length ? sc.enum[sel.selectedIndex] : sel.value);
      sel.addEventListener("change", () => markDirty(readSelected() !== currentVal));
      ctrl.appendChild(sel);
      getValue = readSelected;
    } else if (scType === "array" && isStringArray(sc, currentVal)) {
      const arr = Array.isArray(currentVal) ? currentVal.slice() : [];
      const wrap = document.createElement("div"); wrap.className = "chips-wrap";
      const list = document.createElement("div"); list.className = "chips";
      const redraw = () => {
        list.innerHTML = "";
        arr.forEach((item, idx) => {
          const ch = document.createElement("span"); ch.className = "chip";
          const lb = document.createElement("span"); lb.textContent = item;
          const rm = document.createElement("button"); rm.type = "button"; rm.textContent = "×";
          rm.addEventListener("click", () => { arr.splice(idx, 1); redraw(); markDirty(true); });
          ch.append(lb, rm); list.appendChild(ch);
        });
      };
      const addRow = document.createElement("div"); addRow.className = "chip-add";
      const addInp = document.createElement("input"); addInp.type = "text"; addInp.placeholder = "Add item...";
      const addBtn = document.createElement("button"); addBtn.type = "button"; addBtn.className = "sec"; addBtn.textContent = "+ Add";
      const doAdd = () => { const v = addInp.value.trim(); if (!v) return; arr.push(v); addInp.value = ""; redraw(); markDirty(true); };
      addBtn.addEventListener("click", doAdd);
      addInp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); doAdd(); } });
      addRow.append(addInp, addBtn); wrap.append(list, addRow); ctrl.appendChild(wrap); redraw();
      getValue = () => arr.slice();
    } else if (scType === "array" || scType === "object") {
      const ta = document.createElement("textarea");
      ta.value = currentVal !== undefined ? JSON.stringify(currentVal, null, 2) : (scType === "array" ? "[]" : "{}");
      ta.addEventListener("input", () => markDirty(true));
      ctrl.appendChild(ta);
      getValue = () => {
        const raw = ta.value.trim();
        if (isNullable && raw === "") return null;
        return JSON.parse(raw);
      };
    } else {
      const inp = document.createElement("input");
      inp.type = (scType === "integer" || scType === "number") ? "number" : "text";
      if (currentVal !== undefined && currentVal !== null) inp.value = String(currentVal);
      if (isNullable) inp.placeholder = "null (leave empty)";
      inp.addEventListener("input", () => markDirty(true));
      ctrl.appendChild(inp);
      getValue = () => {
        if (scType === "integer" || scType === "number") {
          const raw = inp.value.trim();
          if (raw === "") {
            if (isNullable) return null;
            throw new Error("Value cannot be empty");
          }
          const num = Number(raw);
          if (!Number.isFinite(num)) throw new Error("Invalid number");
          if (scType === "integer" && !Number.isInteger(num)) throw new Error("Must be an integer");
          return num;
        }
        if (isNullable && inp.value === "") return null;
        return inp.value;
      };
    }

    saveBtn.addEventListener("click", () => {
      let val;
      try { val = getValue(); } catch (e) { setStatus("Invalid value for " + key + ": " + e.message, true); return; }
      setStatus("Saving " + key + "...");
      vscode.postMessage({ type: "save", key, value: val, local: isSecret || activeScope === "local", isSecret });
    });
    row.appendChild(ctrl);

    if (!isSecret && (hasProj || hasLocal)) {
      const pv = document.createElement("div"); pv.className = "provenance";
      const parts = ["Effective: " + JSON.stringify(eff[key])];
      if (hasProj) parts.push("Project: " + JSON.stringify(projLayer[key]));
      if (hasLocal) parts.push("Local: " + JSON.stringify(localLayer[key]));
      pv.textContent = parts.join(" · ");
      row.appendChild(pv);
    }
    fieldsEl.appendChild(row);
  }
  if (rendered === 0) {
    const empty = document.createElement("div"); empty.className = "empty";
    empty.textContent = filterText ? "No settings matching '" + filterText + "'." : "No configurable fields exposed for this module.";
    fieldsEl.appendChild(empty);
  }
}
window.addEventListener("message", (ev) => {
  const m = ev.data || {};
  if (m.type === "state") { state = m.payload; setStatus(""); render(); }
  else if (m.type === "status") { setStatus(m.text || "", String(m.text || "").startsWith("Error:")); }
});
render();
</script>
</body>
</html>`}function Kn(t){return{run:(e,n=!1)=>{let s=t.resolvePy();return xn({pythonExe:s.executable,launcherFlags:s.launcherFlags,realYscbEntryPath:t.realYscbEntryPath,realHostDir:t.realHostDir,argv:e,agentEnvPrefixes:t.agentEnvPrefixes,isSecret:n})}}}var ht=class{constructor(e=new Set){this.allowedActionIds=e}emitter=new c.EventEmitter;onDidChangeTreeData=this.emitter.event;nodes=[];setNodes(e){this.nodes=e,this.emitter.fire()}getTreeItem(e){let s=Array.isArray(e.children)&&e.children.length>0?e.expanded?c.TreeItemCollapsibleState.Expanded:c.TreeItemCollapsibleState.Collapsed:c.TreeItemCollapsibleState.None,r=new c.TreeItem(e.label,s);if(r.id=e.id,r.description=e.description,r.tooltip=e.tooltip||e.description||e.label,e.icon){let l={green:"testing.iconPassed",yellow:"list.warningForeground",red:"testing.iconFailed",blue:"textLink.foreground",muted:"disabledForeground"},d=e.icon_color?l[e.icon_color]:void 0;r.iconPath=d?new c.ThemeIcon(e.icon,new c.ThemeColor(d)):new c.ThemeIcon(e.icon)}e.command&&(r.command={command:"yscb._dispatchNodeCommand",title:e.label,arguments:[e.command]});let a=$n(e,this.allowedActionIds);return a&&(r.contextValue=a),r}getChildren(e){return e?e.children??[]:this.nodes}dispose(){this.emitter.dispose()}};function mt(t){try{return Qn.createHash("sha256").update(me.readFileSync(t)).digest("hex")}catch{return null}}function Jo(t){let e=c.window.createOutputChannel("YS-Codebase");t.subscriptions.push(e);let n=t.extensionPath,s=F.join(n,"yscb-workspace.json"),r=Te(s),a=c.workspace.workspaceFolders?.[0];if(!r||!a){e.appendLine("[yscb] Missing yscb-workspace.json or workspace folder; standing by.");return}let l=mt(F.join(n,"package.json")),d=mt(F.join(n,"dist","extension.js")),p="",m=o=>{let i=o!==void 0?o:Te(s);if(!i)return;let u=mt(F.join(n,"package.json")),f=mt(F.join(n,"dist","extension.js")),b=l!==null&&u!==null&&u!==l||d!==null&&f!==null&&f!==d,h=u!==null&&u!==i.package_json_sha256||f!==null&&f!==i.extension_bundle_sha256;if(b||h){let E=`${u??""}:${f??""}:${i.package_json_sha256}:${i.extension_bundle_sha256}`;if(E===p)return;p=E,e.appendLine("[yscb] Extension manifest or bundle updated on disk; reload window recommended."),c.window.showInformationMessage("YSCB workspace extension updated. Reload window to apply.","Reload Window").then(S=>{S==="Reload Window"&&c.commands.executeCommand("workbench.action.reloadWindow")})}};m();let g=me.realpathSync.native(a.uri.fsPath),v=me.realpathSync.native(F.resolve(g,r.host_dir_rel)),y=me.realpathSync.native(F.resolve(g,r.yscb_root_rel)),w=F.resolve(g,r.yscb_entry_rel),I=F.join(y,".cache","daemon","daemon.json"),_={realProjectRoot:g,realHostDir:v,realYscbRoot:y,uriMounts:r.uri_mounts??{project:"."}},R=new nt,B=()=>{let o=c.workspace.getConfiguration("python").get("defaultInterpreterPath")??"";return R.resolve(v,r.python_executable_hint,o)},j=Kn({resolvePy:B,realYscbEntryPath:w,realHostDir:v,agentEnvPrefixes:r.agent_env_prefixes??[]}),x=new at(I,y,v,o=>e.appendLine(`[rpc] ${o}`));t.subscriptions.push({dispose:()=>x.dispose()});let C=new pt;t.subscriptions.push({dispose:()=>C.dispose()});let H=new ft,_e=new Map,Q=o=>{if(!o||typeof o!="object")return;let i=o;if(typeof i.yscbViewId=="string"&&typeof i.yscbNodeId=="string")return _e.get(i.yscbViewId)?.get(i.yscbNodeId);if(typeof i.id=="string"&&typeof i.label=="string")return o},z=null,De=!1,Ue=!1,ee=null,te=o=>{ee&&(clearTimeout(ee),ee=null),Ue!==o&&(Ue=o,c.commands.executeCommand("setContext","yscb.daemonHover",o))};t.subscriptions.push({dispose:()=>te(!1)}),c.commands.executeCommand("setContext","yscb.daemonHover",!1);let he=null,ne=!1,oe=null,He="",ze="",Le=(o=!1)=>{if(oe){if(z&&De){let i=oe,u=JSON.stringify([i.online,i.pidPort,i.uptimeValue,i.badgeText,i.badgeTone,i.memorySub,i.memoryValue,i.healthSub,i.healthTone,i.healthValue,i.tasksValue,i.inFlightTask,i.inFlightCount,i.inFlightTooltip]);(o||u!==He)&&(He=u,z.webview.postMessage({type:"daemonState",payload:oe}))}if(he&&ne){let i=oe,u=JSON.stringify([i.online,i.alerts,i.workers,i.schedules,i.perfRows,i.logs,i.uriSpaces]);(o||u!==ze)&&(ze=u,he.webview.postMessage({type:"daemonState",payload:oe}))}}},N=async()=>{},O=()=>{},ge={resolveWebviewView(o){z=o,De=!1,o.webview.options={enableScripts:!0},o.webview.html=Wn(Ge()),o.webview.onDidReceiveMessage(i=>{if(i?.type==="ready")De=!0,Le(!0);else if(i?.type==="hover")if(i.active===!0)te(!0);else{ee&&clearTimeout(ee);let u=i.towardHeader===!0?2500:150;ee=setTimeout(()=>{ee=null,te(!1)},u)}}),o.onDidChangeVisibility(()=>{O(),o.visible?C.triggerNow("builtin:daemon"):te(!1)}),o.onDidDispose(()=>{te(!1),z===o&&(z=null,De=!1)}),O()}},$e={resolveWebviewView(o){he=o,ne=!1,o.webview.options={enableScripts:!0},o.webview.html=Gn(Ge()),o.webview.onDidReceiveMessage(async i=>{i?.type==="ready"?(ne=!0,Le(!0),C.triggerNow("builtin:daemon")):i?.type==="openUri"&&typeof i.uri=="string"&&await N({kind:"open_file",target_uri:i.uri})}),o.onDidChangeVisibility(()=>{o.visible&&C.triggerNow("builtin:daemon")}),o.onDidDispose(()=>{he===o&&(he=null,ne=!1)})}},Ce=new ht(new Set(["hide_module","unhide_module"]));t.subscriptions.push(c.window.registerWebviewViewProvider("yscb.daemonRuntime",ge,{webviewOptions:{retainContextWhenHidden:!1}}),c.window.registerWebviewViewProvider("yscb.daemonProfiling",$e,{webviewOptions:{retainContextWhenHidden:!1}}),Ce);let gt=c.window.createTreeView("yscb.modulesConfig",{treeDataProvider:Ce}),be=c.window.createStatusBarItem(c.StatusBarAlignment.Left,100);be.command="workbench.view.extension.yscb-explorer",be.show(),t.subscriptions.push(gt,be);let q=null,J=new Set(Array.isArray(r.hidden_modules)?r.hidden_modules:[]),je=new Set(J),Ae=0,Be=0,Ht=Promise.resolve(),Zn=new dt(y),bt=new ot(y),Ye=[],yt=[],vt=[],Ee=()=>{},le=null,wt=new Map;t.subscriptions.push(c.window.onDidCloseTerminal(o=>{let i=wt.get(o);i!==void 0&&(wt.delete(o),o.exitStatus&&o.exitStatus.code&&o.exitStatus.code!==0&&c.window.showWarningMessage(`YSCB task '${i}' exited with code ${o.exitStatus.code}.`),C.triggerNow("builtin:daemon"))}));let qe=(o,i)=>{let u=B(),f=process.platform==="win32"?"windows":process.platform==="darwin"?"osx":"linux",b=c.workspace.getConfiguration("terminal.integrated").get(`env.${f}`)??{},h=c.window.createTerminal({name:`YSCB: ${o}`,shellPath:u.executable,shellArgs:[...u.launcherFlags,w,...i],cwd:v,env:wn(process.env,b,r.agent_env_prefixes??[])});wt.set(h,o),h.show(!1)},zt=async o=>{let i=c.window.createWebviewPanel(`yscbConfig.${o}`,`YSCB Config: ${o}`,c.ViewColumn.Active,{enableScripts:!0,retainContextWhenHidden:!1}),u=!1;i.onDidDispose(()=>{u=!0});let f=k=>{u||i.webview.postMessage(k)},b=Ge(),h;try{h=await Jt({modId:o,rpc:x,realProjectRoot:g,realYscbRoot:y,headless:j})}catch(k){u||i.dispose(),c.window.showErrorMessage(k instanceof Error?k.message:String(k));return}if(u)return;let E=h.mode==="cold_local",S=h.data.schema,A=(k,M)=>{o==="vscode-support"&&k==="hidden_modules"&&Array.isArray(M.data.effective?.hidden_modules)&&(J=new Set(M.data.effective.hidden_modules.filter(W=>typeof W=="string")),je=new Set(J),Ee())},V=async k=>{let M=await Jt({modId:o,rpc:x,realProjectRoot:g,realYscbRoot:y,loadLocalWhileSleeping:(E||k)&&x.getState()!=="ONLINE",headless:j});return M.mode==="cold_local"&&(E=!0),M.data.schema&&(S=M.data.schema),M};i.webview.html=qn(b,o,h),i.webview.onDidReceiveMessage(async k=>{if(!u)try{if(k.type==="loadLocal"){E=!0;let M=await V(!0);f({type:"state",payload:M})}else if(k.type==="save"&&typeof k.key=="string"){let M=Yn(S,k.key)||!!k.isSecret,W=M||!!k.local;await Wt({modId:o,key:k.key,typedValue:k.value,local:W,isSecret:M,rpc:x,headless:j,onStatus:ce=>f({type:"status",text:ce})});let re=await V(W);A(k.key,re),f({type:"state",payload:re})}else if(k.type==="clearSecret"&&typeof k.key=="string"){if(await c.window.showWarningMessage(`Clear local secret '${o}.${k.key}'?`,{modal:!0},"Clear")!=="Clear"||u)return;await Gt({modId:o,key:k.key,rpc:x,headless:j});let W=await V(!0);f({type:"state",payload:W})}else if(k.type==="unsetLocal"&&typeof k.key=="string"){await Gt({modId:o,key:k.key,rpc:x,headless:j});let M=await V(!0);A(k.key,M),f({type:"state",payload:M}),f({type:"status",text:`Reset '${k.key}' local override.`})}}catch(M){let W=M instanceof Error?M.message:String(M);f({type:"status",text:`Error: ${W}`})}})},we=async(o,i,u)=>{if(i)try{let f=ae(i,_);if(!f.exists){c.window.showInformationMessage(`File does not exist yet: ${f.relPath}`);return}let b=c.Uri.file(f.realPath);if(o==="open_file"){let h=await c.workspace.openTextDocument(b),E=await c.window.showTextDocument(h);if(typeof u=="number"&&u>=1){let S=new c.Position(u-1,0);E.selection=new c.Selection(S,S),E.revealRange(new c.Range(S,S))}}else if(o==="open_preview")if(f.realPath.toLowerCase().endsWith(".md"))await c.commands.executeCommand("markdown.showPreview",b);else{let h=await c.workspace.openTextDocument(b);await c.window.showTextDocument(h)}else if(o==="open_preview_side")if(f.realPath.toLowerCase().endsWith(".md"))await c.commands.executeCommand("markdown.showPreviewToSide",b);else{let h=await c.workspace.openTextDocument(b);await c.window.showTextDocument(h,c.ViewColumn.Beside)}else if(o==="reveal_in_explorer")await c.commands.executeCommand("revealInExplorer",b);else if(o==="copy_relative_path"){let h=F.relative(g,f.realPath).replace(/\\/g,"/");await c.env.clipboard.writeText(h||".")}else o==="copy_path"&&await c.env.clipboard.writeText(f.realPath)}catch(f){c.window.showErrorMessage(f instanceof Error?f.message:String(f))}},Ke=async o=>{try{if(o.kind==="open_file"&&o.target_uri)await we(o.preview===!0?"open_preview":"open_file",o.target_uri,o.line);else if(o.kind==="open_git_diff"&&o.target_uri){let i=ae(o.target_uri,_),u=c.Uri.file(i.realPath);try{await c.commands.executeCommand("git.openChange",u)}catch{if(!i.exists){c.window.showInformationMessage(`File does not exist yet: ${i.relPath}`);return}let f=await c.workspace.openTextDocument(u);await c.window.showTextDocument(f)}}else if(o.kind==="open_diff"&&o.left_uri&&o.right_uri){let i=ae(o.left_uri,_),u=ae(o.right_uri,_);if(!i.exists||!u.exists){c.window.showInformationMessage(`File does not exist yet: ${i.exists?u.relPath:i.relPath}`);return}await c.commands.executeCommand("vscode.diff",c.Uri.file(i.realPath),c.Uri.file(u.realPath),`${i.relPath} ↔ ${u.relPath}`)}else if(o.kind==="open_config"&&o.target_module)await zt(o.target_module);else if(o.kind==="run_task"&&o.task_id){let i=bt.lookup(o.task_id);qe(o.task_id,it(o.task_id,o.args,i))}else if(o.kind==="pick_and_run"&&o.task_id&&o.pick_arg_key&&Array.isArray(o.pick_items)){let i=await c.window.showQuickPick(o.pick_items.map(b=>({label:b.label,description:b.description,value:b.value})),{placeHolder:o.pick_placeholder||"Select option"});if(!i)return;let u={...o.args??{},[o.pick_arg_key]:i.value},f=bt.lookup(o.task_id);qe(o.task_id,it(o.task_id,u,f))}}catch(i){c.window.showErrorMessage(i instanceof Error?i.message:String(i))}};N=Ke,t.subscriptions.push(c.commands.registerCommand("yscb._dispatchNodeCommand",Ke));let Yt="",qt="",Kt=null,Xt=null,Qt=o=>{if(!z)return;z.description=void 0;let i=z.visible?"Daemon & Runtime":o;z.title!==i&&(z.title=i)};O=()=>{let o=Bt(x.getState(),le,q);Qt(o.collapsedTitle)};let xe=()=>{let o=x.getState(),i=o==="ONLINE";Xt!==i&&(Xt=i,c.commands.executeCommand("setContext","yscb.daemonOnline",i));let u=Bt(o,le,q);if(Qt(u.collapsedTitle),u.text!==Yt&&(Yt=u.text,be.text=u.text),u.tooltip!==qt){qt=u.tooltip;let f=new c.MarkdownString(u.tooltip,!0);f.isTrusted=!0,be.tooltip=f}u.severity!==Kt&&(Kt=u.severity,be.backgroundColor=u.severity==="error"?new c.ThemeColor("statusBarItem.errorBackground"):u.severity==="warning"?new c.ThemeColor("statusBarItem.warningBackground"):void 0)},xt=()=>{let o=F.join(g,".vscode","schemas","config"),i=new Set(["core"]);try{for(let h of me.readdirSync(o))h.endsWith(".schema.json")&&i.add(h.slice(0,-12))}catch{}let u=new Set;for(let h of r.contributes?.views??[])u.add(h.owner);for(let h of r.contributes?.status_bar??[])u.add(h.owner);for(let h of r.contributes?.diagnostics??[])u.add(h.owner);let f=new Set([...i,...u,...J]),b=Array.from(f).sort();Ce.setNodes(b.map(h=>{let E=fe(h),S=!E&&J.has(h),A=i.has(h),V=!E&&(u.has(h)||S);return{id:`mod:${h}`,label:h,description:S?"hidden":"",tooltip:A?`Click to open Config GUI for ${h}`:`${h} (UI module)`,icon:S?"eye-closed":"settings-gear",icon_color:S?"muted":"",command:A?{kind:"open_config",target_module:h}:null,action_ids:V?[S?"unhide_module":"hide_module"]:[],action_args:V?{hide_module:{module:h},unhide_module:{module:h}}:void 0}}))},Zt=!1,kt=()=>{},en=[],tn={latestDaemonLogUri:null,latestPerfLogUri:null},Fe=async(o,i,u)=>{H.beginSelfCall();let f=!1;try{let b=await x.callTask(o,i,u);return f=!0,b}catch(b){throw(b instanceof Error?b.message:String(b)).includes("TASK_TIMEOUT")&&(f=!0),b}finally{H.finishSelfCall(f)}},eo=async()=>{if(x.getState()==="ONLINE")try{le=await x.queryStatus()}catch{le=null}else le=null,H.reset();le&&H.observeSnapshot(le.boot_id,le.tasks_handled)&&kt(),xe();let o=!!(he&&he.visible);if(!Zt||z&&z.visible||o){if(Zt=!0,o){let i=Zn.scan();tn={latestDaemonLogUri:Lt(y,"daemon"),latestPerfLogUri:i.latestPerfLogUri},en=An(le?.profiler_summary,i.entries)}oe=Jn(x.getState(),le,q,en,tn,_.uriMounts),Le()}};C.register("builtin:daemon",eo,!0);let St=null,nn=new WeakSet,Xe=()=>{for(let o of Ye)o.includeGitChanges&&C.scheduleDebounced(o.viewId)},on=o=>{nn.has(o)||(nn.add(o),t.subscriptions.push(o.state.onDidChange(Xe)))},to=async()=>{let o=c.extensions.getExtension("vscode.git");if(o)try{let u=(o.isActive?o.exports:await o.activate())?.getAPI?.(1);if(!u)return;St=u;for(let f of u.repositories??[])on(f);t.subscriptions.push(u.onDidOpenRepository(f=>{on(f),Xe()}),u.onDidCloseRepository(()=>Xe())),Xe()}catch{}},no=o=>o===7||o===1?{badge:"U",badgeColor:"green"}:o===6||o===2?{badge:"D",badgeColor:"red"}:o===3?{badge:"R",badgeColor:"blue"}:o>=12&&o<=16?{badge:"!",badgeColor:"red"}:{badge:"M",badgeColor:"yellow"},oo=()=>{if(!St)return[];let o=new Map;for(let i of St.repositories??[]){let u=[...i.state.mergeChanges??[],...i.state.workingTreeChanges??[],...i.state.indexChanges??[]];for(let f of u){if(!f?.uri?.fsPath)continue;let b=F.relative(g,f.uri.fsPath).replace(/\\/g,"/");if(!(!b||b.startsWith("..")||F.isAbsolute(b))&&!o.has(b)){let h=no(f.status);o.set(b,{relPosixPath:b,...h})}}}return Array.from(o.values())},ro=o=>{let i=[];for(let u of o??[])try{let f=ae(u,_),b=F.relative(g,f.realPath).replace(/\\/g,"/");b&&!b.startsWith("..")&&i.push(b)}catch{}return i},so=o=>{let i=new Set(o.item_actions.map($=>$.id)),u=o.render_mode==="dashboard",f=o.include_git_changes===!0,b=f?ro(o.git_changes_exclude_uris):[],h=null,E=null,S=null,A=!1,V=null,k=null,M=()=>{S&&A&&E&&S.webview.postMessage({type:"viewState",payload:E})};if(u){let $={resolveWebviewView(D){S=D,A=!1,D.webview.options={enableScripts:!0},D.webview.html=Hn(Ge(),o.view_id),D.webview.onDidReceiveMessage(async K=>{if(K?.type==="ready")A=!0,M();else if(K?.type==="clickNode"&&typeof K.nodeId=="string"){let P=_e.get(o.view_id)?.get(K.nodeId);P?.command&&await Ke(P.command)}}),D.onDidChangeVisibility(()=>{C.setVisible(o.view_id,D.visible),D.visible&&M()}),D.onDidDispose(()=>{S===D&&(S=null,A=!1,C.setVisible(o.view_id,!1))}),!C.setVisible(o.view_id,D.visible)&&D.visible&&E===null&&C.triggerNow(o.view_id)}};t.subscriptions.push(c.window.registerWebviewViewProvider(o.view_id,$,{webviewOptions:{retainContextWhenHidden:!1}}))}else V=new ht(i),k=c.window.createTreeView(o.view_id,{treeDataProvider:V}),t.subscriptions.push(V,k),k.onDidChangeVisibility($=>C.setVisible(o.view_id,$.visible));Ye.push({owner:o.owner,viewId:o.view_id,includeGitChanges:f,clearView:()=>{V&&k?(V.setNodes([]),k.message=void 0):(_e.delete(o.view_id),E={header_card:null,nodes:[],empty_message:"",context_map:{}},M())},resetDedup:()=>{h=null}});let W=`yscb.viewCache.${o.view_id}`,re=async()=>{let $=null,D=!1;if(x.getState()==="ONLINE")try{let L=await Fe(o.provider_task,{},{priority:"background",allowConditional:!1}),se=ve(L);se&&typeof se=="object"&&!Array.isArray(se)&&($=se,D=!0)}catch(L){e.appendLine(`[view:${o.view_id}] ${L instanceof Error?L.message:String(L)}`)}else o.offline_snapshot_uri&&($=It(o.offline_snapshot_uri,_,L=>e.appendLine(`[view:${o.view_id}] ${L}`)));if(!fe(o.owner)&&J.has(o.owner))return;$||($=t.workspaceState.get(W)??null);let Ne=$?Ln($):[],K=f?Fn(Ne,Bn(oo(),b)):Ne,P={header_card:$?.header_card??null,nodes:K,empty_message:$?.empty_message??""},T=JSON.stringify(P);if(T!==h){if((D||o.offline_snapshot_uri)&&$)try{await t.workspaceState.update(W,$)}catch(L){e.appendLine(`[view:${o.view_id}] cache persist failed: ${L instanceof Error?L.message:String(L)}`)}if(h=T,u){let L=Un(P.header_card,K);_e.set(o.view_id,L);let se={};for(let[Ve,de]of L.entries()){let Je=jn(o.view_id,Ve,de,i);Je&&(se[Ve]=Je)}E={...P,context_map:se},M()}else V&&k&&(V.setNodes(K),k.message=K.length===0&&$?.empty_message?$.empty_message:void 0)}};C.register(o.view_id,re,u?!1:!!k?.visible);let ce=($,D)=>{t.subscriptions.push(c.commands.registerCommand($,async Ne=>{let K=Q(Ne);if(D.confirm_message&&await c.window.showWarningMessage(D.confirm_message,{modal:!0},"Confirm")!=="Confirm")return;let P={...D.default_args,...K?.action_args?.[D.id]??{}};if(D.local_command){let T=typeof P.target_uri=="string"&&P.target_uri.trim()?P.target_uri.trim():pe(K)?.uri,L=typeof P.line=="number"?P.line:K?.command?.line;await we(D.local_command,T,L);return}if(D.task_id){if(D.security_tier==="safe"&&!D.interactive_tty&&!D.confirm_message&&!D.run_in_terminal&&x.getState()==="ONLINE")try{let T=await Fe(D.task_id,P,{priority:"foreground",allowConditional:!1});if(T.ok!==!0){let L=T.error&&typeof T.error=="object"&&!Array.isArray(T.error)?T.error:null;throw new Error(typeof L?.message=="string"?L.message:`Action '${D.title}' failed.`)}C.triggerNow(o.view_id);for(let L of vt)L.owner===o.owner&&C.triggerNow(L.providerId);for(let L of yt)L.owner===o.owner&&C.triggerNow(L.providerId);return}catch(T){c.window.showErrorMessage(T instanceof Error?T.message:String(T));return}qe(D.task_id,it(D.task_id,P,D))}}))};for(let $ of o.header_actions)ce(`yscb.action.${o.owner}.${o.id}.hdr.${$.id}`,$);for(let $ of o.item_actions)ce(`yscb.action.${o.owner}.${o.id}.item.${$.id}`,$)};for(let o of r.contributes?.views??[])so(o);for(let o of r.contributes?.status_bar??[]){let i=o.alignment==="right"?c.StatusBarAlignment.Right:c.StatusBarAlignment.Left,u=c.window.createStatusBarItem(i,o.priority);t.subscriptions.push(u),yt.push({owner:o.owner,providerId:`sb:${o.id}`,item:u}),C.register(`sb:${o.id}`,async()=>{let f=null;if(x.getState()==="ONLINE")try{let b=await Fe(o.provider_task,{},{priority:"background",allowConditional:!1}),h=ve(b);h&&typeof h=="object"&&!Array.isArray(h)&&(f=h)}catch(b){e.appendLine(`[sb:${o.id}] ${b instanceof Error?b.message:String(b)}`),f=null}else o.offline_snapshot_uri&&(f=It(o.offline_snapshot_uri,_,b=>e.appendLine(`[sb:${o.id}] ${b}`)));if(!fe(o.owner)&&J.has(o.owner)){u.hide();return}if(!f||!f.visible){u.hide();return}u.text=f.text,u.tooltip=f.tooltip,u.backgroundColor=f.severity==="error"?new c.ThemeColor("statusBarItem.errorBackground"):f.severity==="warning"?new c.ThemeColor("statusBarItem.warningBackground"):void 0,u.command=f.command?{command:"yscb._dispatchNodeCommand",title:f.text,arguments:[f.command]}:void 0,u.show()})}for(let o of r.contributes?.diagnostics??[]){let i=c.languages.createDiagnosticCollection(`yscb.${o.id}`);t.subscriptions.push(i),vt.push({owner:o.owner,providerId:`diag:${o.id}`,col:i}),C.register(`diag:${o.id}`,async()=>{if(x.getState()==="ONLINE")try{let u=await Fe(o.provider_task,{},{priority:"background",allowConditional:!1}),f=ve(u),b=We(f,"data")??f;if(!fe(o.owner)&&J.has(o.owner)){i.clear();return}if(i.clear(),!b||!Array.isArray(b.items))return;let h=new Map,E=new Map;for(let S of b.items){let A=E.get(S.file_uri);if(A===void 0){try{A=ae(S.file_uri,_).realPath}catch(ce){e.appendLine(`[diag:${o.id}] Skipped invalid URI '${S.file_uri}': ${ce instanceof Error?ce.message:String(ce)}`),A=null}E.set(S.file_uri,A)}if(A===null)continue;let V=Math.max(0,(S.line??1)-1),k=Math.max(0,(S.column??1)-1),M=S.severity==="warning"?c.DiagnosticSeverity.Warning:S.severity==="info"?c.DiagnosticSeverity.Information:c.DiagnosticSeverity.Error,W=new c.Diagnostic(new c.Range(V,k,V,k+1),S.message,M);W.code=S.code;let re=h.get(A)??[];re.push(W),h.set(A,re)}for(let[S,A]of h.entries())i.set(c.Uri.file(S),A)}catch(u){e.appendLine(`[diag:${o.id}] ${u instanceof Error?u.message:String(u)}`)}})}Ee=()=>{let o=new Set;for(let i of Ye){let u=!fe(i.owner)&&J.has(i.owner);o.has(i.owner)||(o.add(i.owner),c.commands.executeCommand("setContext",`yscb.hidden.${i.owner}`,u)),C.setSuspended(i.viewId,u),u&&(i.resetDedup(),i.clearView())}for(let i of yt){let u=!fe(i.owner)&&J.has(i.owner);C.setSuspended(i.providerId,u),u&&i.item.hide()}for(let i of vt){let u=!fe(i.owner)&&J.has(i.owner);C.setSuspended(i.providerId,u),u&&i.col.clear()}xt()};let rn=(o,i)=>{let u=o?.action_args?.[i?"hide_module":"unhide_module"]?.module??(o?.id?.startsWith("mod:")?o.id.slice(4):void 0);if(!u||fe(u))return;let f;try{f=Vn(Array.from(J),u,i)}catch(h){c.window.showErrorMessage(h instanceof Error?h.message:String(h));return}J=new Set(f),Ee();let b=++Be;Ae+=1,Ht=Ht.then(async()=>{b===Be&&(await Wt({modId:"vscode-support",key:"hidden_modules",typedValue:f,local:!0,isSecret:!1,rpc:x,headless:j}),je=new Set(f))}).catch(h=>{b===Be&&(J=new Set(je),Ee()),c.window.showErrorMessage(h instanceof Error?h.message:String(h))}).finally(()=>{Ae=Math.max(0,Ae-1)})},_t=async o=>{let i=Lt(y,o);if(!i){c.window.showInformationMessage(`No .jsonl log file found yet under cache://logs/${o}/.`);return}await Ke({kind:"open_file",target_uri:i})},Re=null,io=()=>{if(Re){Re.show(!1);return}let o="\x1B[36myscb>\x1B[0m ",i=new c.EventEmitter,u=new ct(y),f=new lt,b=[],h=0,E="",S=!1,A=null,V=[],k=null,M=null,W=!1,re=()=>{i.fire(`\r\x1B[2K${o}${E}`)},ce=P=>{if(!f.isSelfPid(P.pid)&&!(!S&&P.caller_mode==="event")){if(A){V.push(P);return}i.fire(`\r\x1B[2K${Ot(P)}${o}${E}`)}},$=()=>{if(V.length===0)return;let P=V;V=[];for(let T of P)!f.isSelfPid(T.pid)&&(S||T.caller_mode!=="event")&&i.fire(Ot(T))},D=()=>{if(!W){f.prune();for(let P of u.pollNewRecords())ce(P)}},Ne=P=>{let T=P.trim();if(i.fire(`\r
`),!T){i.fire(o);return}if((b.length===0||b[b.length-1]!==T)&&(b.push(T),b.length>100&&b.shift()),h=b.length,T==="clear"||T===":clear"){i.fire(`\x1B[2J\x1B[H${o}`);return}if(T===":events"){S=!S,i.fire(`\x1B[90mBackground [EVENT] logs: ${S?"ON":"OFF"}\x1B[0m\r
${o}`);return}if(T===":help"){i.fire(["\x1B[1mYSCB Console Commands:\x1B[0m",`  <mod> <cmd> [args...]   Run any yscb command directly (e.g. 'aw plan status', 'ast grep "foo"')`,"  :events                 Toggle background [EVENT] activity lines (currently "+(S?"ON":"OFF")+")","  clear / :clear / Ctrl+L Clear screen","  Ctrl+C                  Cancel running command or clear line",""].join(`\r
`)+o);return}let L=Pn(T);if(L.error){i.fire(`\x1B[31m${L.error}\x1B[0m\r
${o}`);return}if(L.argv.length===0){i.fire(o);return}let se;try{se=B()}catch(U){i.fire(`\x1B[31m${U instanceof Error?U.message:String(U)}\x1B[0m\r
${o}`);return}let Ve=Tt(process.env,r.agent_env_prefixes??[]);Ve.TERM="xterm-256color";let de=Xn.spawn(se.executable,[...se.launcherFlags,w,...L.argv],{cwd:v,shell:!1,windowsHide:!0,env:Ve,stdio:["ignore","pipe","pipe"]});A=de,f.trackStart(de.pid);let Je=new Ut.StringDecoder("utf8"),fn=new Ut.StringDecoder("utf8"),et=U=>{!W&&U&&i.fire(U.replace(/\r?\n/g,`\r
`))};de.stdout?.on("data",U=>et(Je.write(U))),de.stderr?.on("data",U=>et(fn.write(U)));let mn=(U,hn)=>{if(A===de){if(f.trackExit(de.pid),W){A=null;return}et(Je.end()),et(fn.end()),hn?i.fire(`\x1B[31m${hn}\x1B[0m\r
`):U&&U!==0&&i.fire(`\x1B[90m[exit ${U}]\x1B[0m\r
`);try{D()}finally{A=null}$(),i.fire(o)}};de.on("error",U=>mn(1,`Spawn error: ${U.message}`)),de.on("close",U=>mn(U))},K={onDidWrite:i.event,open:()=>{u.seedToCurrentEof();let P=F.join(y,".cache","logs","perf");k=c.workspace.createFileSystemWatcher(new c.RelativePattern(P,"*.jsonl")),k.onDidCreate(D),k.onDidChange(D),M=setInterval(D,500),i.fire(`\x1B[1mYS-Codebase Console & Live Activity Stream\x1B[0m \x1B[90m(type '<mod> <cmd>' or ':help')\x1B[0m\r
${o}`)},close:()=>{W=!0,M&&clearInterval(M),M=null,k?.dispose(),k=null,A&&(A.kill(),A=null),i.dispose(),Re=null},handleInput:P=>{if(A){P===""&&(i.fire(`^C\r
`),A.kill("SIGINT"));return}if(P==="\r"){let T=E;E="",Ne(T)}else if(P==="")E="",i.fire(`^C\r
${o}`);else if(P==="\f")i.fire(`\x1B[2J\x1B[H${o}${E}`);else if(P===""||P==="\b"){let T=Array.from(E);T.length>0&&(T.pop(),E=T.join(""),re())}else if(P==="\x1B[A")b.length>0&&h>0&&(h-=1,E=b[h],re());else if(P==="\x1B[B")h<b.length-1?(h+=1,E=b[h]):(h=b.length,E=""),re();else if(!P.startsWith("\x1B")){let T=P.replace(/[\r\n\x00-\x1f\x7f]/g,"");T&&(E+=T,i.fire(T))}}};Re=c.window.createTerminal({name:"YSCB Console",pty:K}),Re.show(!1)};t.subscriptions.push({dispose:()=>Re?.dispose()});let sn=(o,i)=>typeof o.message=="string"?o.message:typeof o.error=="string"?o.error:typeof o.error?.message=="string"?String(o.error.message):i;t.subscriptions.push(c.commands.registerCommand("yscb.startDaemon",async()=>{if(!q){q="starting",xe();try{await j.run(["--json","daemon","start"],!1),x.tryConnectFromDisk(!0)}catch(o){c.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{q=null,xe()}}}),c.commands.registerCommand("yscb.reloadDaemon",async()=>{if(!(x.getState()!=="ONLINE"||q)){q="reloading",xe();try{let o=await x.sendControl("control_reload",{modules:[]});if(o.ok===!1)throw new Error(sn(o,"Daemon reload rejected."))}catch(o){c.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{q=null,xe(),C.triggerNow("builtin:daemon")}}}),c.commands.registerCommand("yscb.stopDaemon",async()=>{if(!(x.getState()!=="ONLINE"||q)){q="stopping",xe();try{let o=await x.sendControl("control_stop",{force:!1});if(o.ok===!1)throw new Error(sn(o,"Daemon stop rejected."))}catch(o){c.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{q=null,xe()}}}),c.commands.registerCommand("yscb.refreshAll",()=>{x.tryConnectFromDisk(!0),Ze()}),c.commands.registerCommand("yscb.openConfigGui",async()=>{let o=await c.window.showInputBox({prompt:"Module ID to configure",value:"core"});o&&o.trim()&&await zt(o.trim())}),c.commands.registerCommand("yscb.openConsole",io),c.commands.registerCommand("yscb.syncWorkspace",()=>qe("vscode.sync",["vscode","sync"])),c.commands.registerCommand("yscb.openLatestDaemonLog",()=>_t("daemon")),c.commands.registerCommand("yscb.hideModule",o=>rn(o,!0)),c.commands.registerCommand("yscb.unhideModule",o=>rn(o,!1)),c.commands.registerCommand("yscb.node.openInEditor",o=>{let i=Q(o);return we("open_file",pe(i)?.uri,i?.command?.line)}),c.commands.registerCommand("yscb.node.openPreview",o=>we("open_preview",pe(Q(o))?.uri)),c.commands.registerCommand("yscb.node.openPreviewSide",o=>we("open_preview_side",pe(Q(o))?.uri)),c.commands.registerCommand("yscb.node.revealInExplorer",o=>we("reveal_in_explorer",pe(Q(o))?.uri)),c.commands.registerCommand("yscb.node.copyRelativePath",o=>we("copy_relative_path",pe(Q(o))?.uri)),c.commands.registerCommand("yscb.node.copyPath",o=>we("copy_path",pe(Q(o))?.uri)),c.commands.registerCommand("yscb.daemonStatusBarMenu",async()=>{let o=x.getState()==="ONLINE",i=[{label:"$(dashboard) Focus Daemon & Runtime View",description:"Open YS-Codebase sidebar",action:"focus"},...o?[{label:"$(refresh) Reload Daemon",description:"Gracefully reload workspace modules",action:"reload"},{label:"$(debug-stop) Stop Daemon",description:"Shut down workspace daemon",action:"stop"}]:[{label:"$(play) Start Daemon",description:"Wake workspace daemon",action:"start"}],{label:"$(sync) Refresh All Views",description:"Re-query daemon and active views",action:"refresh"},{label:"$(output) Open Latest Daemon Log",description:"cache://logs/daemon/*.jsonl",action:"daemon_log"},{label:"$(graph-line) Open Latest Perf Trace",description:"cache://logs/perf/*.jsonl",action:"perf_log"}],u=await c.window.showQuickPick(i,{placeHolder:`YS-Codebase Daemon (${x.getState()})`});u&&(u.action==="focus"?await c.commands.executeCommand("workbench.view.extension.yscb-explorer"):u.action==="start"?await c.commands.executeCommand("yscb.startDaemon"):u.action==="reload"?await c.commands.executeCommand("yscb.reloadDaemon"):u.action==="stop"?await c.commands.executeCommand("yscb.stopDaemon"):u.action==="refresh"?await c.commands.executeCommand("yscb.refreshAll"):u.action==="daemon_log"?await _t("daemon"):u.action==="perf_log"&&await _t("perf"))}));let Qe=c.workspace.createFileSystemWatcher(new c.RelativePattern(F.dirname(I),"daemon.json")),Ct=()=>x.tryConnectFromDisk();Qe.onDidCreate(Ct),Qe.onDidChange(Ct),Qe.onDidDelete(Ct),t.subscriptions.push(Qe);let an=(o,i)=>{if(o.size!==i.size)return!1;for(let u of o)if(!i.has(u))return!1;return!0},Et=c.workspace.createFileSystemWatcher(new c.RelativePattern(n,"yscb-workspace.json")),ln=()=>{R.invalidate(),bt.invalidate();let o=Te(s);if(Ae===0&&o&&Array.isArray(o.hidden_modules)){let i=new Set(o.hidden_modules.filter(u=>typeof u=="string"));je=new Set(i),an(J,i)||(J=i,Ee())}m(o)};Et.onDidCreate(ln),Et.onDidChange(ln),t.subscriptions.push(Et);let ao=F.join(g,".vscode","schemas","config"),Nt=c.workspace.createFileSystemWatcher(new c.RelativePattern(ao,"*.schema.json"));Nt.onDidCreate(()=>xt()),Nt.onDidDelete(()=>xt()),t.subscriptions.push(Nt);let cn=new Map,Pt=(o,i)=>{for(let u of i??[]){let f=cn.get(u);if(f){f.add(o);continue}f=new Set([o]),cn.set(u,f);let b=u.includes(".cache"),h=b?kn(u,y):null,E=h?new c.RelativePattern(h.baseDir,h.pattern):new c.RelativePattern(a,u),S=c.workspace.createFileSystemWatcher(E),A=V=>{let k=F.relative(g,V.fsPath).replace(/\\/g,"/");if(!In(k,r.yscb_root_rel,b))for(let M of f)C.scheduleDebounced(M)};S.onDidCreate(A),S.onDidChange(A),S.onDidDelete(A),t.subscriptions.push(S)}};for(let o of r.contributes?.views??[])Pt(o.view_id,o.watch_globs);for(let o of r.contributes?.status_bar??[])Pt(`sb:${o.id}`,o.watch_globs);for(let o of r.contributes?.diagnostics??[])Pt(`diag:${o.id}`,o.watch_globs);let dn=[],un=o=>{if(o.realPath)try{let i=me.lstatSync(o.realPath);return i.isSymbolicLink()?ut(o.uri,_):i.isFile()?`${i.mtimeMs}:${i.size}`:null}catch{return null}return ut(o.uri,_)},pn=(o,i,u)=>{if(!u)return;let f=null;try{f=ae(u,_).realPath}catch{f=null}let b={owner:o,providerId:i,uri:u,realPath:f,lastStat:ut(u,_)};if(dn.push(b),!!f)try{let h=c.workspace.createFileSystemWatcher(new c.RelativePattern(F.dirname(f),F.basename(f))),E=()=>{b.lastStat=un(b),x.getState()!=="ONLINE"&&C.scheduleDebounced(i)};h.onDidCreate(E),h.onDidChange(E),h.onDidDelete(E),t.subscriptions.push(h)}catch{}};for(let o of r.contributes?.views??[])pn(o.owner,o.view_id,o.offline_snapshot_uri);for(let o of r.contributes?.status_bar??[])pn(o.owner,`sb:${o.id}`,o.offline_snapshot_uri);kt=()=>{for(let o of r.contributes?.views??[])C.triggerNow(o.view_id);for(let o of r.contributes?.status_bar??[])C.triggerNow(`sb:${o.id}`);for(let o of r.contributes?.diagnostics??[])C.triggerNow(`diag:${o.id}`)};let Ze=()=>{C.triggerNow("builtin:daemon"),kt()},lo=async()=>{if(Ae>0||x.getState()!=="ONLINE")return;let o=Be;try{let i=await Fe("core.config.get",{module:"vscode-support",key:"hidden_modules"},{priority:"background",allowConditional:!1});if(Ae>0||Be!==o)return;let u=ve(i),f=We(u,"data")?.value;if(Array.isArray(f)){let b=new Set(f.filter(h=>typeof h=="string"));je=new Set(b),an(J,b)||(J=b,Ee())}}catch{}};x.onStateChange(()=>{let o=x.getState();if((q==="starting"&&o==="ONLINE"||q==="stopping"&&o==="SLEEPING")&&(q=null),o==="CONNECTING"){xe();return}o==="ONLINE"&&lo(),Ze()}),t.subscriptions.push(c.window.onDidChangeWindowState(o=>{o.focused&&(x.tryConnectFromDisk(!1),Ze())}));let co=Math.max(500,Math.min(3e4,r.status_poll_ms||2e3)),Me=0,uo=setInterval(()=>{let o=x.getState(),i=c.window.state.focused;if(o==="ONLINE"){i?(Me=0,C.triggerNow("builtin:daemon")):(Me+=1,Me%2===0&&C.triggerNow("builtin:daemon"));return}if(o==="SLEEPING"){if(i)Me=0;else if(Me+=1,Me%3!==0)return;x.tryConnectFromDisk(!1);for(let u of dn){if(!fe(u.owner)&&J.has(u.owner))continue;let f=un(u);f!==u.lastStat&&(u.lastStat=f,C.triggerNow(u.providerId))}}},co);t.subscriptions.push({dispose:()=>clearInterval(uo)}),Ee(),Ye.some(o=>o.includeGitChanges)&&to(),x.tryConnectFromDisk(),Ze()}function Wo(){}0&&(module.exports={activate,deactivate});
