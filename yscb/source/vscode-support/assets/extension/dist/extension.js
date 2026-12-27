"use strict";var un=Object.create;var tt=Object.defineProperty;var pn=Object.getOwnPropertyDescriptor;var fn=Object.getOwnPropertyNames;var mn=Object.getPrototypeOf,hn=Object.prototype.hasOwnProperty;var gn=(t,e)=>{for(var n in e)tt(t,n,{get:e[n],enumerable:!0})},go=(t,e,n,s)=>{if(e&&typeof e=="object"||typeof e=="function")for(let r of fn(e))!hn.call(t,r)&&r!==n&&tt(t,r,{get:()=>e[r],enumerable:!(s=pn(e,r))||s.enumerable});return t};var q=(t,e,n)=>(n=t!=null?un(mn(t)):{},go(e||!t||!t.__esModule?tt(n,"default",{value:t,enumerable:!0}):n,t)),bn=t=>go(tt({},"__esModule",{value:!0}),t);var Jn={};gn(Jn,{activate:()=>Vn,deactivate:()=>Wn});module.exports=bn(Jn);var Ko=q(require("node:child_process")),Xo=q(require("node:crypto")),he=q(require("node:fs")),j=q(require("node:path")),Gt=require("node:string_decoder"),d=q(require("vscode"));var Eo=q(require("node:crypto")),Ie=q(require("node:fs")),No=q(require("node:net"));var rt=q(require("node:child_process")),X=q(require("node:fs")),st=q(require("node:path")),yn=["YSCB_CALLER_MODE","ANTIGRAVITY_AGENT","ANTIGRAVITY_CONVERSATION_ID","ANTIGRAVITY_TRAJECTORY_ID","ANTIGRAVITY_SESSION","AGY_AGENT","AGY_SESSION","CLAUDECODE","CLAUDE_CODE_ENTRYPOINT","CLAUDE_CODE_SESSION_ID","CLAUDE_CODE_SSE_PORT","CODEX_SANDBOX","CODEX_THREAD_ID","CODEX_CI","GEMINI_CLI","CURSOR_AGENT","OPENCODE","AIDER_SESSION","WINDSURF_AGENT"],vn=["CI","GITHUB_ACTIONS","GITLAB_CI","TF_BUILD","BUILDKITE","CIRCLECI","TRAVIS","JENKINS_URL","BITBUCKET_BUILD_NUMBER"],yo=new Set([...yn,...vn]);function se(t=process.platform){return t==="win32"?st.win32:st.posix}function Ne(t,e=process.platform){let s=se(e).resolve(t);return e==="win32"?s.replace(/[.\s]+$/,"").toLowerCase():s}function xe(t,e,n=process.platform){let s=se(n),r=s.relative(Ne(t,n),Ne(e,n));return r===""||!r.startsWith("..")&&!s.isAbsolute(r)}function bo(t,e){let n=e.platform??process.platform,s=se(n),r=Ne(t,n),a=s.join(e.realYscbRoot,"config.local");if(xe(a,r,n))return!0;let c=Ne(s.join(e.realHostDir,"yscb.config.local.json"),n);if(r===c)return!0;let l=Ne(s.join(e.realYscbRoot,".cache","daemon","daemon.json"),n);if(r===l)return!0;let p=r.replace(/\\/g,"/").toLowerCase(),b=p.slice(p.lastIndexOf("/")+1);return!!(p.endsWith("/.git/config")||p===".git/config"||b===".env"||b.startsWith(".env.")||b.endsWith(".pem")||b.endsWith(".key")||b.endsWith(".p12"))}function wn(t,e,n){let s=se(n),r=[],a=s.resolve(t);for(;;)try{if(X.lstatSync(a).isSymbolicLink()){let b;try{b=X.realpathSync.native(a)}catch{throw new Error("ACCESS_DENIED: dangling symlink rejected.")}if(!e.some(g=>xe(g,b,n)))throw new Error("ACCESS_DENIED: symlink target escapes allowed workspace roots.");a=b}let l=X.realpathSync.native(a);if(!e.some(b=>xe(b,l,n)))throw new Error("ACCESS_DENIED: resolved path escapes allowed workspace roots.");return r.length===0?{realPath:l,exists:!0}:{realPath:s.join(l,...r.reverse()),exists:!1}}catch(c){let l=c?.code;if(l==="ENOENT"){let p=s.dirname(a);if(p===a)throw new Error("ACCESS_DENIED: unable to resolve workspace path root.");r.push(s.basename(a)),a=p;continue}throw c instanceof Error&&c.message.startsWith("ACCESS_DENIED")?c:new Error(`ACCESS_DENIED: failed to stat path (${l??"error"}).`)}}function ie(t,e,n=!1){let s=e.platform??process.platform,r=se(s);if(typeof t!="string")throw new Error("ACCESS_DENIED: URI must be a string.");let a=t.indexOf("://");if(a<=0)throw new Error(`ACCESS_DENIED: malformed SemanticUri '${t}'.`);let c=t.slice(0,a),l=t.slice(a+3);if(l.startsWith("@/")||l==="@")throw new Error(`ACCESS_DENIED: unbound module placeholder in URI '${t}'.`);if(/[\x00-\x1f\x7f]/.test(l)||l.includes("\\")||l.includes(":")||l.startsWith("/"))throw new Error(`ACCESS_DENIED: forbidden character or prefix in URI '${t}'.`);let p=l===""?[]:l.split("/");for(let R of p){if(R===""||R==="."||R==="..")throw new Error(`ACCESS_DENIED: forbidden path segment in URI '${t}'.`);if(s==="win32"&&/[.\s]$/.test(R))throw new Error(`ACCESS_DENIED: trailing dot or space in Windows URI segment '${R}'.`)}let b=Object.prototype.hasOwnProperty.call(e.uriMounts,c)?e.uriMounts[c]:void 0;if(typeof b!="string")throw new Error(`ACCESS_DENIED: URI scheme '${c}://' is not exported in uri_mounts.`);let g=[e.realProjectRoot,e.realHostDir,e.realYscbRoot],k=r.resolve(e.realProjectRoot,b),v=wn(k,g,s),E=v.realPath,O=E,_=v.exists;for(let R=0;R<p.length;R+=1){let F=p[R],y=r.join(O,F);if(!_){O=y;continue}try{if(X.lstatSync(y).isSymbolicLink()){let H=X.realpathSync.native(y);if(!xe(E,H,s)||!g.some(Z=>xe(Z,H,s)))throw new Error(`ACCESS_DENIED: symlink '${F}' escapes mount boundary.`);O=H}else O=s==="linux"?y:X.realpathSync.native(y)}catch(S){let H=S?.code;if(H==="ENOENT"){let Z=!1;try{X.lstatSync(y).isSymbolicLink()&&(Z=!0)}catch{Z=!1}if(Z)throw new Error(`ACCESS_DENIED: dangling symlink '${F}' rejected.`);_=!1,O=y;continue}throw S instanceof Error&&S.message.startsWith("ACCESS_DENIED")?S:new Error(`ACCESS_DENIED: path verification failed (${H??"error"}).`)}}let W=p.length>0?r.join(E,...p):E;if(!xe(E,O,s)||!g.some(R=>xe(R,O,s))||bo(W,e)||bo(O,e))throw new Error(`ACCESS_DENIED: target '${t}' violates workspace boundary or secret denylist.`);return{realPath:O,exists:_,relPath:l}}function vo(t,e){let n=t.toUpperCase();return yo.has(n)?!0:e.some(s=>s.length>0&&n.startsWith(s))}function Dt(t=process.env,e=[]){let n=e.map(r=>r.toUpperCase()).filter(Boolean),s={...t};for(let r of Object.keys(s))vo(r,n)&&delete s[r];return s}function wo(t=process.env,e={},n=[]){let s=n.map(c=>c.toUpperCase()).filter(Boolean),r={};for(let c of yo)r[c]=null;for(let c of[...Object.keys(t),...Object.keys(e)])vo(c,s)&&(r[c]=null),c.toUpperCase()==="TERM"&&c!=="TERM"&&(r[c]=null);let a=t.TERM;return r.TERM=!a||a.trim().toLowerCase()==="dumb"?"xterm-256color":a,r}var ot=class{cached=null;cacheKey="";invalidate(){this.cached=null,this.cacheKey=""}resolve(e,n,s="",r=process.platform,a=xn){let c=`${r}|${e}|${n}|${s}`;if(this.cached&&this.cacheKey===c)return this.cached;let l=se(r),p=[];n&&l.isAbsolute(n)&&p.push({executable:n,launcherFlags:[]});let b=r==="win32"?l.join(e,".venv","Scripts","python.exe"):l.join(e,".venv","bin","python");p.push({executable:b,launcherFlags:[]}),s&&s.trim()&&p.push({executable:s.trim(),launcherFlags:[]}),r==="win32"?(p.push({executable:"python.exe",launcherFlags:[]}),p.push({executable:"py.exe",launcherFlags:["-3"]})):(p.push({executable:"python3",launcherFlags:[]}),p.push({executable:"python",launcherFlags:[]}));for(let g of p)if(a(g.executable,g.launcherFlags))return this.cached=g,this.cacheKey=c,g;throw new Error("No executable Python 3.11+ interpreter found for current OS/container.")}};function xn(t,e){try{return rt.execFileSync(t,[...e,"-c","import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"],{shell:!1,windowsHide:!0,timeout:1500,stdio:"ignore"}),!0}catch{return!1}}function it(t,e={},n){let s;if(Array.isArray(n?.cli_command_path)&&n.cli_command_path.length>0)s=n.cli_command_path.map(a=>String(a));else{let a=t.split(".").filter(Boolean);s=a[0]==="core"&&a.length>1?a.slice(1):a}let r=new Set;if(Array.isArray(n?.cli_positional_fields)){for(let a of n.cli_positional_fields)if(Object.prototype.hasOwnProperty.call(e,a)){let c=e[a];if(Array.isArray(c)){for(let l of c)l!=null&&s.push(typeof l=="string"?l:JSON.stringify(l));r.add(a)}else c!=null&&(s.push(typeof c=="string"?c:JSON.stringify(c)),r.add(a))}}for(let[a,c]of Object.entries(e)){if(r.has(a))continue;let l=`--${a.replace(/_/g,"-")}`;typeof c=="boolean"?c&&s.push(l):c!=null&&s.push(l,typeof c=="string"?c:JSON.stringify(c))}return s}function kn(t,e=!1){if(e)throw new Error("SECURITY_BLOCKED: secret values are strictly forbidden in CLI argv.");for(let n of t)if(typeof n!="string"||n.includes("\0"))throw new Error("SECURITY_BLOCKED: CLI argument contains forbidden NUL byte.")}async function xo(t){kn(t.argv,t.isSecret===!0);let e=[...t.launcherFlags,t.realYscbEntryPath,...t.argv];return new Promise((n,s)=>{rt.execFile(t.pythonExe,e,{cwd:t.realHostDir,shell:!1,windowsHide:!0,env:Dt(process.env,t.agentEnvPrefixes),timeout:t.timeoutMs??15e3,maxBuffer:4*1024*1024},(r,a,c)=>{if(r){let l=new Error(`Headless yscb invocation failed (code=${String(r.code??"err")}).`);s(l);return}n({stdout:String(a),stderr:String(c)})})})}var _n=/^[a-z][a-z0-9_-]{0,63}$/,nt=class{constructor(e,n=process.platform){this.platform=n;this.modulesRoot=se(n).join(e,".modules")}modulesRoot;cache=new Map;invalidate(){this.cache.clear()}lookup(e){let n=e.indexOf(".");if(n<=0)return;let s=e.slice(0,n);return _n.test(s)?this.loadModuleTasks(s)?.get(e):void 0}loadModuleTasks(e){let s=se(this.platform).join(this.modulesRoot,e,"tasks.index.json");try{let r=X.lstatSync(s);if(!r.isFile()||r.isSymbolicLink())return null;let a=X.realpathSync.native(this.modulesRoot),c=X.realpathSync.native(s);if(!xe(a,c,this.platform))return null;let l=this.cache.get(e);if(l&&l.mtimeMs===r.mtimeMs&&l.size===r.size)return l.tasks;let p=JSON.parse(X.readFileSync(c,"utf8")),b=Array.isArray(p?.tasks)?p.tasks:[],g=new Map;for(let k of b){if(!k||typeof k!="object"||Array.isArray(k))continue;let v=k,E=typeof v.task_id=="string"?v.task_id:"";if(!E)continue;let O={};if(Array.isArray(v.command_path)&&v.command_path.length>0&&v.command_path.every(_=>typeof _=="string"&&_.length>0)&&(O.cli_command_path=e==="core"?[...v.command_path]:[e,...v.command_path]),Array.isArray(v.args)){let _=[];for(let W of v.args)if(W&&typeof W=="object"&&!Array.isArray(W)){let R=W.field;typeof R=="string"&&R.length>0&&_.push(R)}_.length>0&&(O.cli_positional_fields=_)}g.set(E,O)}return this.cache.set(e,{mtimeMs:r.mtimeMs,size:r.size,tasks:g}),g}catch{return null}}};function ko(t,e,n=process.platform){let s=t.replace(/\\/g,"/"),r=/(?:^|\/)\.cache\/(.+)$/.exec(s);if(!r)return null;let a=r[1].split("/");if(a.length===0)return null;for(let b of a)if(!b||b==="."||b===".."||b.includes(":")||/[\x00-\x1f\x7f]/.test(b))return null;let c=se(n),l=c.join(e,".cache"),p=0;for(;p<a.length-1&&!/[*?[\]{}]/.test(a[p]);)p+=1;if(p>0){let b=c.join(l,...a.slice(0,p));if(!xe(l,b,n))return null;try{let g=X.lstatSync(b);if(g.isDirectory()&&!g.isSymbolicLink())return{baseDir:b,pattern:a.slice(p).join("/")}}catch{}}return{baseDir:l,pattern:a.join("/")}}var _o=2,Rt=64*1024*1024,Sn=2e3,So=[250,600,1200];function At(t){let e={kind:t.kind,stream_id:t.stream_id,payload:t.payload};t.meta&&Object.keys(t.meta).length>0&&(e.meta=t.meta);let n=Buffer.from(JSON.stringify(e),"utf8");if(n.length>Rt)throw new Error(`RPC frame exceeds ${Rt} bytes.`);let s=Buffer.allocUnsafe(4);return s.writeUInt32BE(n.length,0),Buffer.concat([s,n])}function Cn(t,e,n=process.platform){let s=se(n);if(typeof t!="string"||!s.isAbsolute(t))return!1;try{let r=Ie.realpathSync.native(t);return Ne(r,n)===Ne(e,n)}catch{return!1}}function Co(t,e,n=process.platform){try{let s=Ie.readFileSync(t,"utf8"),r=JSON.parse(s);return typeof r.pid!="number"||typeof r.host!="string"||typeof r.port!="number"||!Number.isInteger(r.port)||r.port<1||r.port>65535||typeof r.boot_id!="string"||typeof r.auth_token!="string"||typeof r.workspace_root!="string"||!Cn(r.workspace_root,e,n)?null:r}catch{return null}}var at=class{constructor(e,n,s,r=()=>{},a=process.platform){this.endpointPath=e;this.realYscbRoot=n;this.realHostDir=s;this.logFn=r;this.platform=a}state="SLEEPING";connectionEpoch=0;socket=null;currentBootId=null;currentPort=null;staleBootId=null;staleEndpointMtimeMs=null;bootRetryBootId=null;bootRetryCount=0;retryTimer=null;nextStreamId=1;recvBuffer=Buffer.alloc(0);pendingControls=new Map;pendingCalls=new Map;onlineWaiters=[];stateListeners=[];getState(){return this.state}getEpoch(){return this.connectionEpoch}onStateChange(e){return this.stateListeners.push(e),()=>{this.stateListeners=this.stateListeners.filter(n=>n!==e)}}setState(e){if(this.state!==e){if(this.state=e,e==="ONLINE"){let n=this.onlineWaiters.splice(0);for(let s of n)clearTimeout(s.timer),s.resolve()}for(let n of this.stateListeners)try{n(e)}catch{}}}rejectAllPending(e){for(let[n,s]of this.pendingControls.entries())clearTimeout(s.timer),this.pendingControls.delete(n),s.reject(new Error(e));for(let[n,s]of this.pendingCalls.entries())clearTimeout(s.timer),this.pendingCalls.delete(n),s.reject(new Error(`${e} (task=${s.taskId}, stream=${n})`));if(this.state==="STOPPING"){let n=this.onlineWaiters.splice(0);for(let s of n)clearTimeout(s.timer),s.reject(new Error(e))}}allocateStreamId(){let e=0;for(;this.pendingCalls.has(this.nextStreamId)||this.nextStreamId>2147483645;)if(this.nextStreamId=this.nextStreamId>=2147483645?1:this.nextStreamId+2,e+=1,e>1e5)throw new Error("RPC stream_id space exhausted.");let n=this.nextStreamId;return this.nextStreamId=n>=2147483645?1:n+2,n}clearRetryTimer(){this.retryTimer!==null&&(clearTimeout(this.retryTimer),this.retryTimer=null)}readEndpointMtimeMs(){try{return Ie.statSync(this.endpointPath).mtimeMs}catch{return null}}tryConnectFromDisk(e=!1){if(this.state==="STOPPING")return;e&&(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0);let n=Co(this.endpointPath,this.realYscbRoot,this.platform);if(!n){if(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.state==="SLEEPING")return;this.disconnectToSleeping("DAEMON_GONE");return}if(!e&&this.staleBootId!==null&&n.boot_id===this.staleBootId){let s=this.readEndpointMtimeMs();if(s===null||s===this.staleEndpointMtimeMs)return;this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0}(this.state==="ONLINE"||this.state==="CONNECTING")&&this.currentBootId===n.boot_id||(this.bootRetryBootId!==n.boot_id&&(this.bootRetryBootId=n.boot_id,this.bootRetryCount=0),this.connectEndpoint(n))}connectEndpoint(e){let n=this.currentBootId;this.connectionEpoch+=1;let s=this.connectionEpoch;if(this.socket){let l=this.socket;this.socket=null,l.removeAllListeners(),l.destroy()}this.recvBuffer=Buffer.alloc(0),n!==null&&n!==e.boot_id?this.rejectAllPending("DAEMON_RESTARTED"):this.rejectAllPending("RPC_RECONNECTING"),this.currentBootId=e.boot_id,this.currentPort=e.port,this.staleBootId=null,this.setState("CONNECTING");let r=No.createConnection({host:e.host,port:e.port});r.setNoDelay(!0),this.socket=r;let a=setTimeout(()=>{s!==this.connectionEpoch||this.state!=="CONNECTING"||(this.logFn(`RPC handshake timeout (boot=${e.boot_id.slice(0,8)}).`),this.staleBootId=e.boot_id,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.disconnectToSleeping("HANDSHAKE_TIMEOUT"))},Sn),c=l=>{if(clearTimeout(a),s!==this.connectionEpoch)return;let p=this.currentBootId,b=this.currentPort;this.socket===r&&(this.socket=null),r.removeAllListeners(),r.destroy(),this.recvBuffer=Buffer.alloc(0),this.rejectAllPending(l);let g=this.state==="CONNECTING",k=Co(this.endpointPath,this.realYscbRoot,this.platform);if(!k){this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.currentBootId=null,this.currentPort=null,this.setState("SLEEPING");return}if(k.boot_id===p&&k.port===b){if(this.currentBootId=null,this.currentPort=null,g&&l==="RPC_TRANSPORT_ERROR"&&p!==null&&this.bootRetryCount<So.length){let v=So[this.bootRetryCount];this.bootRetryBootId=p,this.bootRetryCount+=1,this.setState("SLEEPING"),this.clearRetryTimer(),this.retryTimer=setTimeout(()=>{this.retryTimer=null,this.state==="SLEEPING"&&this.tryConnectFromDisk(!1)},v);return}this.staleBootId=p,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.setState("SLEEPING");return}this.bootRetryBootId=k.boot_id,this.bootRetryCount=0,this.connectEndpoint(k)};r.on("connect",()=>{if(s!==this.connectionEpoch)return;let l=At({kind:"hello",stream_id:0,payload:{protocol:_o,auth_token:e.auth_token,boot_id:e.boot_id,workspace_root:this.realYscbRoot}});r.write(l)}),r.on("data",l=>{s===this.connectionEpoch&&(this.recvBuffer=this.recvBuffer.length===0?l:Buffer.concat([this.recvBuffer,l]),this.drainFrames(s,e.boot_id,a))}),r.on("error",()=>c("RPC_TRANSPORT_ERROR")),r.on("close",()=>c("RPC_TRANSPORT_CLOSED"))}drainFrames(e,n,s){for(;this.recvBuffer.length>=4;){let r=this.recvBuffer.readUInt32BE(0);if(r>Rt){this.disconnectToSleeping("FRAME_TOO_LARGE");return}if(this.recvBuffer.length<4+r)return;let a=this.recvBuffer.subarray(4,4+r).toString("utf8");this.recvBuffer=this.recvBuffer.length===4+r?Buffer.alloc(0):this.recvBuffer.subarray(4+r);let c;try{c=JSON.parse(a)}catch{this.disconnectToSleeping("FRAME_JSON_INVALID");return}if(e!==this.connectionEpoch)return;this.handleInboundFrame(c,n,s)}}handleInboundFrame(e,n,s){if(e.kind==="hello_ack"&&e.stream_id===0){clearTimeout(s),e.payload?.ok===!0&&e.payload?.protocol===_o&&e.payload?.boot_id===n?(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.setState("ONLINE")):(this.staleBootId=n,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.disconnectToSleeping("HELLO_REJECTED"));return}if(e.kind==="control_ack"&&e.stream_id===0){let r=typeof e.meta?.req_id=="string"?e.meta.req_id:"",a=this.pendingControls.get(r);a&&(clearTimeout(a.timer),this.pendingControls.delete(r),a.resolve(e.payload??{}));return}if(e.kind==="call_result"&&e.stream_id>0){let r=this.pendingCalls.get(e.stream_id);if(r){clearTimeout(r.timer),this.pendingCalls.delete(e.stream_id);let a=e.payload&&typeof e.payload=="object"?e.payload:{},c=typeof e.meta?.error_code=="string"?e.meta.error_code:"",l=typeof e.meta?.error_message=="string"?e.meta.error_message:"";a.ok!==!0&&!a.error&&(c||l)?r.resolve({...a,ok:!1,error:{code:c||"RPC_ERROR",message:l||"Daemon task rejected."}}):r.resolve(a)}}}disconnectToSleeping(e){if(this.clearRetryTimer(),this.connectionEpoch+=1,this.socket){let n=this.socket;this.socket=null,n.removeAllListeners(),n.destroy()}this.recvBuffer=Buffer.alloc(0),this.currentBootId=null,this.currentPort=null,this.rejectAllPending(e),this.state!=="STOPPING"&&this.setState("SLEEPING")}waitForOnline(e=1e4){return this.state==="ONLINE"?Promise.resolve():this.state==="STOPPING"?Promise.reject(new Error("EXTENSION_DISPOSED")):new Promise((n,s)=>{let r={resolve:n,reject:s,timer:setTimeout(()=>{this.onlineWaiters=this.onlineWaiters.filter(a=>a!==r),s(new Error(`Timed out waiting ${e}ms for daemon HELLO_ACK.`))},e)};this.onlineWaiters.push(r),this.tryConnectFromDisk(!0)})}sendControl(e,n,s=5e3){if(this.state!=="ONLINE"||!this.socket)return Promise.reject(new Error("RPC_NOT_ONLINE"));let r=Eo.randomBytes(12).toString("hex"),a=At({kind:e,stream_id:0,payload:n,meta:{req_id:r}});return new Promise((c,l)=>{let p=setTimeout(()=>{this.pendingControls.delete(r),l(new Error(`Control frame '${e}' timed out after ${s}ms.`))},s);this.pendingControls.set(r,{resolve:c,reject:l,timer:p}),this.socket.write(a)})}async queryStatus(e=3e3){let n=await this.sendControl("control_status",{},e);return n.ok===!0&&n.status&&typeof n.status=="object"?n.status:null}callTask(e,n,s={}){if(this.state!=="ONLINE"||!this.socket)return Promise.reject(new Error(`RPC_NOT_ONLINE (task=${e})`));let r=s.priority??"background",a=s.allowConditional??!1,c=s.timeoutMs??15e3,l=this.allocateStreamId(),p={task_id:e,raw_input:n,workspace_root:this.realYscbRoot,caller_cwd:this.realHostDir,caller_env:{},caller_surface:"sdk",priority:r,approval_scope:[],allow_conditional:a,timeout_ms:c,propagation:{},client_owns_flight_logs:!1,include_presentation:!1},b=At({kind:"call_start",stream_id:l,payload:p});return new Promise((g,k)=>{let v=setTimeout(()=>{this.pendingCalls.delete(l),this.logFn(`RPC timeout (task=${e}, stream=${l}, code=TASK_TIMEOUT).`),k(new Error(`RPC timeout (task=${e}, stream=${l}, code=TASK_TIMEOUT).`))},c);this.pendingCalls.set(l,{taskId:e,resolve:g,reject:k,timer:v}),this.socket.write(b)})}dispose(){this.setState("STOPPING"),this.disconnectToSleeping("EXTENSION_DISPOSED")}};function ke(t){if(t.ok!==!0){let e=t.error,n=typeof e?.code=="string"?e.code:"RPC_ERROR",s=typeof e?.message=="string"?e.message:"Daemon task failed.";throw new Error(`[${n}] ${s}`)}return t.raw_value}var pe=q(require("node:fs")),Ot=q(require("node:path")),Mt=2*1024*1024,En=3e4;function Po(t){if(t.includes("\0"))return{argv:[],error:"Command contains forbidden NUL byte."};let e=[],n="",s=!1,r=null,a=!1;for(let c=0;c<t.length;c+=1){let l=t[c];if(a){n+=l,s=!0,a=!1;continue}if(r==="'"){l==="'"?r=null:n+=l;continue}if(r==='"'){l==='"'?r=null:l==="\\"&&c+1<t.length&&(t[c+1]==='"'||t[c+1]==="\\")?a=!0:n+=l;continue}if(l==="'"||l==='"'){r=l,s=!0;continue}if(l==="\\"&&c+1<t.length&&(t[c+1]===" "||t[c+1]==="'"||t[c+1]==='"')){a=!0,s=!0;continue}if(/\s/.test(l)){s&&(e.push(n),n="",s=!1);continue}n+=l,s=!0}return a&&(n+="\\",s=!0),r!==null?{argv:[],error:`Unclosed ${r} quote in command.`}:(s&&e.push(n),e.length>0&&e[0].toLowerCase()==="yscb"&&e.shift(),{argv:e})}function Nn(t){let e=t.trim();if(!e)return null;try{let n=JSON.parse(e);if(!n||typeof n!="object"||Array.isArray(n))return null;let s=typeof n.task_id=="string"?n.task_id:"";if(!s)return null;let r=Array.isArray(n.args)?n.args.filter(a=>typeof a=="string"):[];return{ts_utc:typeof n.ts_utc=="string"?n.ts_utc:"",epoch_ms:typeof n.epoch_ms=="number"&&Number.isFinite(n.epoch_ms)?n.epoch_ms:0,trace_id:typeof n.trace_id=="string"?n.trace_id:"",pid:typeof n.pid=="number"&&Number.isFinite(n.pid)?n.pid:-1,task_id:s,args:r,caller_mode:typeof n.caller_mode=="string"?n.caller_mode.toLowerCase():"unknown",executed_hot:n.executed_hot===!0,exit_code:typeof n.exit_code=="number"&&Number.isFinite(n.exit_code)?n.exit_code:0,ok:n.ok!==!1,error_code:typeof n.error_code=="string"?n.error_code:"",duration_ms:typeof n.duration_ms=="number"&&Number.isFinite(n.duration_ms)?n.duration_ms:0}}catch{return null}}function Pn(t){return t===""?'""':/[\s"']/.test(t)?`"${t.replace(/\\/g,"\\\\").replace(/"/g,'\\"')}"`:t}function Tn(t){let e=/T(\d{2}:\d{2}:\d{2})/.exec(t);return e?e[1]:new Date().toISOString().slice(11,19)}function $t(t){let e=Tn(t.ts_utc),n=t.caller_mode.toUpperCase(),r=`[${n==="SDK"?" SDK ":n.padEnd(5)}]`,a;t.caller_mode==="agent"?a=`\x1B[36m${r}\x1B[0m`:t.caller_mode==="human"?a=`\x1B[32m${r}\x1B[0m`:t.caller_mode==="event"?a=`\x1B[35m${r}\x1B[0m`:a=`\x1B[33m${r}\x1B[0m`;let c=t.executed_hot?"\x1B[90m[HOT]\x1B[0m ":"\x1B[90m[COLD]\x1B[0m",l=t.ok?"\x1B[32m✓\x1B[0m":"\x1B[31m✗\x1B[0m",p=t.args.length>0?t.args.map(Pn).join(" "):t.task_id,b=`\x1B[90m(${Math.round(t.duration_ms)}ms)\x1B[0m`,g=t.ok?"":` \x1B[31m[${t.error_code||`exit=${t.exit_code}`}]\x1B[0m`;return`\x1B[90m${e}\x1B[0m ${a} ${c} ${l} ${p} ${b}${g}\r
`}var ct=class{active=new Set;recent=new Map;trackStart(e){typeof e=="number"&&e>0&&this.active.add(e)}trackExit(e,n=Date.now()){typeof e=="number"&&e>0&&(this.active.delete(e),this.recent.set(e,n+En))}isSelfPid(e,n=Date.now()){if(e<=0)return!1;if(this.active.has(e))return!0;let s=this.recent.get(e);return s===void 0?!1:s>=n?!0:(this.recent.delete(e),!1)}prune(e=Date.now()){for(let[n,s]of this.recent.entries())s<e&&this.recent.delete(n)}},lt=class{perfDir;offsets=new Map;remainders=new Map;constructor(e){this.perfDir=Ot.join(e,".cache","logs","perf")}listRegularJsonlFiles(){let e;try{e=pe.readdirSync(this.perfDir).filter(s=>s.endsWith(".jsonl")).sort()}catch{return[]}let n=[];for(let s of e){let r=Ot.join(this.perfDir,s);try{let a=pe.lstatSync(r);if(a.isSymbolicLink()||!a.isFile())continue;n.push({name:s,fullPath:r,size:a.size})}catch{continue}}return n}seedToCurrentEof(){this.offsets.clear(),this.remainders.clear();for(let e of this.listRegularJsonlFiles())this.offsets.set(e.name,e.size)}pollNewRecords(){let e=this.listRegularJsonlFiles(),n=new Set,s=[];for(let r of e){n.add(r.name);let a=this.offsets.get(r.name);if((a===void 0||r.size<a)&&(a=0,this.remainders.delete(r.name)),r.size<=a){this.offsets.set(r.name,r.size);continue}let c=a,l=r.size-c;l>Mt&&(c=r.size-Mt,l=Mt,this.remainders.delete(r.name));let p,b=null;try{b=pe.openSync(r.fullPath,"r"),p=Buffer.allocUnsafe(l);let O=pe.readSync(b,p,0,l,c);p=p.subarray(0,O),this.offsets.set(r.name,c+O)}catch{continue}finally{if(b!==null)try{pe.closeSync(b)}catch{}}let g=this.remainders.get(r.name),k=g&&g.length>0?Buffer.concat([g,p]):p,v=0,E=k.indexOf(10,v);for(;E!==-1;){let O=k.subarray(v,E).toString("utf8"),_=Nn(O);_&&s.push(_),v=E+1,E=k.indexOf(10,v)}v<k.length?this.remainders.set(r.name,Buffer.from(k.subarray(v))):this.remainders.delete(r.name)}for(let r of Array.from(this.offsets.keys()))n.has(r)||(this.offsets.delete(r),this.remainders.delete(r));return s}};var G=q(require("node:fs")),De=q(require("node:path"));function Dn(t,e=0,n=65536){let s=null;try{s=G.openSync(t,"r");let r=G.fstatSync(s),a=e;r.size<a&&(a=0);let c=r.size-a;if(c<=0)return{entries:[],nextOffset:a};let l=a,p=c;c>n&&(l=r.size-n,p=n);let b=Buffer.allocUnsafe(p),g=G.readSync(s,b,0,p,l),k=b.subarray(0,g),v=l+g,E=k;if(l>0){let W=k.indexOf(10);if(W===-1)return{entries:[],nextOffset:v};E=k.subarray(W+1)}let O=E.toString("utf8"),_=[];for(let W of O.split(/\r?\n/)){let R=W.trim();if(R)try{let F=JSON.parse(R);F&&typeof F=="object"&&!Array.isArray(F)&&_.push(F)}catch{}}return{entries:_,nextOffset:v}}catch{return{entries:[],nextOffset:e}}finally{if(s!==null)try{G.closeSync(s)}catch{}}}function Ae(t){let e=null;try{e=G.openSync(t,"r");let n=G.readFileSync(e,"utf8");return JSON.parse(n)}catch{return null}finally{if(e!==null)try{G.closeSync(e)}catch{}}}function It(t,e,n){try{let s=ie(t,e,!1);return s.exists?Ae(s.realPath):null}catch(s){return n?.(s),null}}function ut(t,e){try{let n=ie(t,e,!1);if(!n.exists)return null;let s=G.lstatSync(n.realPath);return!s.isFile()||s.isSymbolicLink()?null:`${s.mtimeMs}:${s.size}`}catch{return null}}function To(t,e,n){if(!/^[a-z][a-z0-9_-]{0,63}$/.test(n))throw new Error(`Invalid module ID: '${n}'`);let s=De.join(t,".vscode","schemas","config",`${n}.schema.json`),r=De.join(e,"config",n,"config.project.json"),a=Ae(s),c=Ae(r)??{};return{schema:a,projectLayer:c}}function Do(t,e){let n=new Map,s=t?.by_task;if(s&&typeof s=="object"&&!Array.isArray(s))for(let[a,c]of Object.entries(s)){if(!c||typeof c!="object"||Array.isArray(c))continue;let l=c,p=typeof l.avg_ms=="number"?l.avg_ms:typeof l.max_ms=="number"?l.max_ms:0,b=typeof l.count=="number"?l.count:void 0,g=`online:${a}`;n.set(g,{turn_id:g,task_id:a,duration_ms:p,source:"online",count:b})}let r=t?.recent_turns??t?.turns;if(Array.isArray(r))for(let a of r){if(!a||typeof a!="object"||Array.isArray(a))continue;let c=a,l=typeof c.trace_id=="string"?c.trace_id:typeof c.turn_id=="string"?c.turn_id:"",p=typeof c.task_id=="string"?c.task_id:"unknown",b=typeof c.duration_ms=="number"?c.duration_ms:0;l&&n.set(l,{turn_id:l,task_id:p,duration_ms:b,source:"online"})}for(let a=e.length-1;a>=0;a-=1){let c=e[a],l=typeof c.trace_id=="string"?c.trace_id:typeof c.turn_id=="string"?c.turn_id:"";if(!l||n.has(l))continue;let p=typeof c.task_id=="string"?c.task_id:"unknown",b=typeof c.duration_ms=="number"?c.duration_ms:0,g=typeof c._source_uri=="string"?c._source_uri:void 0;n.set(l,{turn_id:l,task_id:p,duration_ms:b,source:"disk",source_uri:g})}return Array.from(n.values())}function Lt(t,e){let n=De.join(t,".cache","logs",e);try{let s=G.readdirSync(n).filter(c=>c.endsWith(".jsonl")),r=null,a=-1;for(let c of s)try{let l=G.lstatSync(De.join(n,c));if(!l.isFile()||l.isSymbolicLink())continue;(l.mtimeMs>a||l.mtimeMs===a&&(r===null||c>r))&&(a=l.mtimeMs,r=c)}catch{}return r?`cache://logs/${e}/${r}`:null}catch{return null}}var dt=class{perfDir;fileCache=new Map;constructor(e){this.perfDir=De.join(e,".cache","logs","perf")}scan(){let e;try{e=G.readdirSync(this.perfDir).filter(p=>p.endsWith(".jsonl")).sort()}catch{return this.fileCache.clear(),{latestPerfLogUri:null,entries:[]}}let n=null,s=-1,r=[];for(let p of e){let b=De.join(this.perfDir,p);try{let g=G.lstatSync(b);if(!g.isFile()||g.isSymbolicLink())continue;r.push({name:p,fullPath:b,mtimeMs:g.mtimeMs,size:g.size}),(g.mtimeMs>s||g.mtimeMs===s&&(n===null||p>n))&&(s=g.mtimeMs,n=p)}catch{continue}}let a=r.slice(-3),c=new Set(a.map(p=>p.name));for(let p of Array.from(this.fileCache.keys()))c.has(p)||this.fileCache.delete(p);let l=[];for(let p of a){let b=this.fileCache.get(p.name);if(b&&b.mtimeMs===p.mtimeMs&&b.size===p.size){for(let E of b.entries)l.push(E);continue}let g=Dn(p.fullPath,0,65536),k=`cache://logs/perf/${p.name}`,v=g.entries.map(E=>({...E,_source_uri:k}));this.fileCache.set(p.name,{mtimeMs:p.mtimeMs,size:p.size,entries:v});for(let E of v)l.push(E)}return{latestPerfLogUri:n?`cache://logs/perf/${n}`:null,entries:l}}};function Je(t,e){if(!t||typeof t!="object"||Array.isArray(t))return null;let n=t[e];return n&&typeof n=="object"&&!Array.isArray(n)?n:null}var An=4,Rn=350,Mn=12,Ao=1e3,Ro=/^[a-z][a-z0-9_-]{0,63}$/,On=new Set(["core","vscode-support"]),$n=new Set([".git","node_modules",".venv","__pycache__"]);function Oo(t,e,n=!1){let s=t.replace(/\\/g,"/").replace(/^\/+/,""),r=s.split("/");for(let a of r)if($n.has(a))return!0;if(!n){let a=e.replace(/\\/g,"/").replace(/^\.\//,"").replace(/\/+$/,""),c=a&&a!=="."?`${a}/.cache/`:".cache/";if(s.startsWith(c)||s.includes("/.cache/"))return!0}return!1}var pt=class{constructor(e=Rn,n=An){this.debounceMs=e;this.maxConcurrent=n}timers=new Map;inFlight=new Set;dirty=new Set;visible=new Map;stale=new Set;suspended=new Set;runners=new Map;waitQueue=[];activeCount=0;disposed=!1;register(e,n,s=!0){this.runners.set(e,n),this.visible.set(e,s)}setVisible(e,n){this.visible.set(e,n),n&&this.stale.has(e)&&!this.suspended.has(e)&&(this.stale.delete(e),this.triggerNow(e))}setSuspended(e,n){if(n){this.suspended.add(e);let r=this.timers.get(e);r&&(clearTimeout(r),this.timers.delete(e)),this.dirty.delete(e),this.stale.delete(e);return}this.suspended.delete(e)&&(this.visible.get(e)===!1?this.stale.add(e):this.triggerNow(e))}scheduleDebounced(e){if(this.disposed||this.suspended.has(e))return;if(this.visible.get(e)===!1){this.stale.add(e);return}let n=this.timers.get(e);n&&clearTimeout(n);let s=setTimeout(()=>{this.timers.delete(e),this.triggerNow(e)},this.debounceMs);this.timers.set(e,s)}triggerNow(e){if(!(this.disposed||this.suspended.has(e))){if(this.visible.get(e)===!1){this.stale.add(e);return}if(this.inFlight.has(e)){this.dirty.add(e);return}this.executeSingleFlight(e)}}acquireSlot(){return this.activeCount<this.maxConcurrent?(this.activeCount+=1,Promise.resolve()):new Promise(e=>{this.waitQueue.push(()=>{this.activeCount+=1,e()})})}releaseSlot(){this.activeCount=Math.max(0,this.activeCount-1);let e=this.waitQueue.shift();e&&e()}async executeSingleFlight(e){let n=this.runners.get(e);if(n){this.inFlight.add(e);try{await this.acquireSlot();try{this.disposed||await n()}catch{}finally{this.releaseSlot()}}finally{this.inFlight.delete(e),!this.disposed&&!this.suspended.has(e)&&this.dirty.has(e)&&(this.dirty.delete(e),this.visible.get(e)!==!1?this.executeSingleFlight(e):this.stale.add(e))}}}dispose(){this.disposed=!0;for(let e of this.timers.values())clearTimeout(e);this.timers.clear(),this.dirty.clear(),this.stale.clear()}};function $o(t){let e=0;function n(s,r){if(r>Mn||e>=Ao)return[];let a=[];for(let c of s){if(e>=Ao)break;e+=1;let l=Array.isArray(c.children)?n(c.children,r+1):[];a.push({...c,children:l})}return a}return n(Array.isArray(t.nodes)?t.nodes:[],1)}function fe(t){if(!t||typeof t!="object")return null;let e=typeof t.resource_uri=="string"&&t.resource_uri.trim()?t.resource_uri.trim():null,n=t.command?.kind==="open_file"&&typeof t.command.target_uri=="string"&&t.command.target_uri.trim()?t.command.target_uri.trim():null,s=e??n;if(!s)return null;let r=t.resource_kind==="dir"?"dir":"file",a=r==="file"&&s.toLowerCase().endsWith(".md");return{uri:s,kind:r,isMarkdown:a}}function Io(t,e){let n=[],s=fe(t);if(s&&(n.push("res:any",s.kind==="dir"?"res:dir":"res:file"),s.isMarkdown&&n.push("res:md")),Array.isArray(t.action_ids)&&t.action_ids.length>0)for(let r of t.action_ids)e.has(r)&&n.push(`act:${r}`);return n.length>0?`yscbNode ${n.join(" ")}`:void 0}function Lo(t,e,n,s){let r=fe(n),a=Array.isArray(n.action_ids)?n.action_ids.filter(l=>s.has(l)):[];if(!r&&a.length===0)return null;let c={webviewSection:"yscbNode",preventDefaultContextMenuItems:!0,yscbViewId:t,yscbNodeId:e};r&&(c.yscbResAny=!0,r.kind==="dir"?c.yscbResDir=!0:(c.yscbResFile=!0,r.isMarkdown&&(c.yscbResMd=!0)));for(let l of a)c[`yscbAct_${l}`]=!0;return c}var ft=class{lastBootId=null;lastTasksHandled=null;selfBudget=0;recordSelfDispatch(){this.selfBudget+=1}cancelSelfDispatch(){this.selfBudget>0&&(this.selfBudget-=1)}reset(){this.lastBootId=null,this.lastTasksHandled=null,this.selfBudget=0}observeSnapshot(e,n){if(this.lastBootId===null||this.lastTasksHandled===null)return this.lastBootId=e,this.lastTasksHandled=n,this.selfBudget=0,!1;if(e!==this.lastBootId)return this.lastBootId=e,this.lastTasksHandled=n,this.selfBudget=0,!0;let s=Math.max(0,n-this.lastTasksHandled);if(this.lastTasksHandled=n,s===0)return!1;let r=Math.min(s,this.selfBudget);return this.selfBudget-=r,s-r>0}};function In(t,e){let n=t.replace(/\\/g,"/").replace(/^\/+/,"");for(let s of e){let r=s.replace(/\\/g,"/").replace(/^\/+/,"").replace(/\/+$/,"");if(!(!r||r===".")&&(n===r||n.startsWith(`${r}/`)))return!0}return!1}function jo(t,e){let n=t.filter(r=>r.relPosixPath&&!In(r.relPosixPath,e)).sort((r,a)=>r.relPosixPath.localeCompare(a.relPosixPath));if(n.length===0)return null;let s=n.slice(0,100).map(r=>{let a=r.relPosixPath.lastIndexOf("/"),c=a>=0?r.relPosixPath.slice(a+1):r.relPosixPath,l=a>=0?r.relPosixPath.slice(0,a):"",p=`project://${r.relPosixPath}`;return{id:`yscb:git:file:${r.relPosixPath}`,label:`${r.badge}  ${c}`,description:l,tooltip:`[${r.badge}] ${r.relPosixPath} (Click for Git Diff)`,icon:"diff",icon_color:r.badgeColor,command:{kind:"open_git_diff",target_uri:p},resource_uri:p,resource_kind:"file"}});return n.length>100&&s.push({id:"yscb:git:overflow",label:`… and ${n.length-100} more changed file(s)`,icon:"ellipsis",icon_color:"muted"}),{id:"yscb:git:changed",label:`Changed Files (${n.length})`,icon:"git-branch",icon_color:"blue",expanded:!1,children:s}}function Bo(t,e){if(!e)return[...t];let n=[...t],s=n.findIndex(r=>Array.isArray(r.children)&&r.children.length>0);return s>=0?n.splice(s,0,e):n.push(e),n}function me(t){return On.has(t)}function Fo(t,e,n){if(!Ro.test(e))throw new Error(`Invalid module ID: '${e}'`);let s=new Set;for(let r of t)typeof r=="string"&&Ro.test(r)&&s.add(r);return n?s.add(e):s.delete(e),Array.from(s).sort()}function mt(t){let e=Number.isFinite(t)&&t>=0?Math.floor(t):0;if(e<60)return`${e}s`;let n=Math.floor(e/60),s=e%60;if(n<60)return s>0?`${n}m ${s}s`:`${n}m`;let r=Math.floor(n/60),a=n%60;return a>0?`${r}h ${a}m`:`${r}h`}function jt(t){if(!t||typeof t!="object"||Array.isArray(t))return null;let e=t.draining===!0,n=t.quiesced===!0,s=t.resuming===!0,r=t.reloading_all===!0,a=Array.isArray(t.reloading_modules)?t.reloading_modules.map(p=>String(p)).filter(p=>p.length>0):[],c=typeof t.quiesce_waiters=="number"&&t.quiesce_waiters>0?t.quiesce_waiters:0;if(!e&&!n&&!s&&!r&&a.length===0&&c===0)return null;let l=[];return n&&l.push("quiesced"),e&&l.push("draining"),s&&l.push("resuming"),r&&l.push("reloading_all"),a.length>0&&l.push(`reloading=[${a.join(", ")}]`),typeof t.epoch=="number"&&l.push(`epoch=${t.epoch}`),t.leased===!0&&l.push("leased"),c>0&&l.push(`waiters=${c}`),l.join(", ")}function Pe(t,e=0){return typeof t=="number"&&Number.isFinite(t)?t:e}function Mo(t){let e=Number.isFinite(t)&&t>=0?Math.floor(t):0;if(e<60)return"<1m";let n=Math.floor(e/60);if(n<60)return`${n}m`;let s=Math.floor(n/60),r=n%60;return r>0?`${s}h ${r}m`:`${s}h`}function Bt(t,e,n=null){if(n==="reloading")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · RELOADING",tooltip:`**YS-Codebase Daemon** — Reloading workspace modules...

Click to open the YS-Codebase panel.`,severity:"normal"};if(n==="starting"||t==="CONNECTING")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · STARTING",tooltip:`**YS-Codebase Daemon** — Connecting...

Click to open the YS-Codebase panel.`,severity:"normal"};if(n==="stopping"||t==="STOPPING")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · STOPPING",tooltip:`**YS-Codebase Daemon** — Stopping...

Click to open the YS-Codebase panel.`,severity:"warning"};if(!e||t!=="ONLINE")return{text:"$(circle-slash) YSCB",collapsedTitle:"Daemon · OFFLINE",tooltip:["**YS-Codebase Daemon** — `OFFLINE`","","Daemon is sleeping (will not auto-wake).","","[$(play) Start Daemon](command:yscb.startDaemon) · [$(output) Latest Log](command:yscb.openLatestDaemonLog)"].join(`
`),severity:"normal"};let s=Math.round(Pe(e.daemon_rss_mb)),r=e.idle_ttl_remaining_sec===null?"exempt":`~${Mo(Pe(e.idle_ttl_remaining_sec))}`,a=Mo(Pe(e.uptime_sec)),c=Array.isArray(e.degraded_modules)?e.degraded_modules:[],l=Pe(e.background_error_count),p=Array.isArray(e.active_locks)?e.active_locks:[],b=Array.isArray(e.active_tier1_workers)?e.active_tier1_workers:[],g=Math.max(Pe(e.total_in_flight_tasks),Array.isArray(e.in_flight_tasks)?e.in_flight_tasks.length:0),k=Pe(e.active_foreground_calls)+Pe(e.active_background_turns),v=jt(e.quiesce_state),E=e.quiesce_state,O=String(e.state||"UNKNOWN").toUpperCase(),_=O==="RELOADING"||!!(E&&typeof E=="object"&&!Array.isArray(E)&&(E.reloading_all===!0||Array.isArray(E.reloading_modules)&&E.reloading_modules.length>0)),W=!_&&(g>0||k>0||O!=="READY"),R=[];c.length>0&&R.push(`degraded:${c.length}`),l>0&&R.push(`bgErr:${l}`);let F="normal",y=_||W?"$(sync~spin)":"$(pulse)";R.length>0?(F=c.length>0?"error":"warning",y="$(warning)"):v&&!_&&(F="warning",y="$(debug-pause)");let S=`${y} YSCB`,H=_?`Daemon · RELOADING (${s}M)`:W?`Daemon · RUNNING (${s}M)`:R.length>0?`Daemon · ${O} (${R.join(", ")})`:`Daemon · READY (${s}M)`,Q=[`**YS-Codebase Daemon** — \`${_?"RELOAD":W?"RUNNING":O}\``,"",`- **PID / Port**: \`${e.pid}\` / \`${e.port}\``,`- **Memory / Uptime**: \`~${s} MiB\` · \`${a}\``,`- **Idle TTL**: \`${r}\``,`- **Tasks**: handled \`${Pe(e.tasks_handled)}\` · in-flight \`${g}\` · workers \`${b.length}\``,`- **Health**: locks \`${p.length}\` · degraded \`${c.length}\` · bg errors \`${l}\``];return v&&Q.push(`- **Quiesce**: \`${v}\``),Q.push("","[$(refresh) Reload](command:yscb.reloadDaemon) · [$(debug-stop) Stop](command:yscb.stopDaemon) · [$(output) Daemon Log](command:yscb.openLatestDaemonLog)"),{text:S,collapsedTitle:H,tooltip:Q.join(`
`),severity:F}}function K(t,e=0){return typeof t=="number"&&Number.isFinite(t)?t:e}function Vo(t,e,n,s,r,a){let c=Object.entries(a).map(([P,$])=>({scheme:P,rel:$})),l=[...s].sort((P,$)=>$.duration_ms-P.duration_ms).slice(0,8).map(P=>({taskId:P.task_id,avgMs:P.duration_ms,count:P.count,sourceUri:P.source_uri}));if(!e||t!=="ONLINE"){let P=n==="starting"||t==="CONNECTING"?"STARTING":n==="stopping"||t==="STOPPING"?"STOPPING":"OFFLINE";return{connectionState:t,busyAction:n,online:!1,badgeText:P,badgeTone:P==="OFFLINE"?"muted":"yellow",pidPort:"-",ttlText:"-",ttlPercent:0,memoryValue:"-",memorySub:"-",uptimeValue:"-",uptimeSub:"-",tasksValue:"0",healthValue:"-",healthSub:"0L · 0E",healthTone:"muted",inFlightCount:0,inFlightTask:"",inFlightTooltip:"Daemon is sleeping (zero auto-wake).",alerts:[],workers:[],schedules:[],perfRows:l,logs:r,uriSpaces:c}}let p=e.quiesce_state,b=jt(p),g=String(e.state||"UNKNOWN").toUpperCase(),k=n==="reloading"||g==="RELOADING"||!!(p&&typeof p=="object"&&!Array.isArray(p)&&(p.reloading_all===!0||Array.isArray(p.reloading_modules)&&p.reloading_modules.length>0)),v=Array.isArray(e.in_flight_tasks)?e.in_flight_tasks:[],E=Math.max(K(e.total_in_flight_tasks),v.length),O=K(e.queued_background_events),_=K(e.active_foreground_calls)+K(e.active_background_turns),W=!k&&(E>0||_>0||g!=="READY"),R=Array.isArray(e.degraded_modules)?e.degraded_modules:[],F=Array.isArray(e.recent_background_errors)?e.recent_background_errors:[],y=Math.max(K(e.background_error_count),F.length),S=Array.isArray(e.active_locks)?e.active_locks:[],H=Array.isArray(e.active_tier1_workers)?e.active_tier1_workers:[],Z=Array.isArray(e.periodic_schedules)?e.periodic_schedules:[],Q=k?"RELOAD":W?"RUNNING":g,Y="green";R.length>0||y>0?(R.length>0&&(Q="DEGRADED"),Y="red"):(k||b)&&(Y="yellow");let ge=e.idle_ttl_remaining_sec,Ge=ge===null?"exempt":mt(K(ge)),be=ge===null?100:Math.max(0,Math.min(100,Math.round(K(ge)/600*100))),Re=H.reduce((P,$)=>P+K($.rss_mb),0),ye=H.length>0?`+${Re.toFixed(0)}M · ${H.length}w`:"daemon",ae=[];for(let P of R)ae.push({tone:"red",text:`Degraded: ${P}`});b&&ae.push({tone:"yellow",text:`Quiesce: ${b}`});for(let P of F.slice(0,5)){let $=P;ae.push({tone:"red",text:`${String($.code??"BG_ERROR")}: ${String($.source_task??$.task_id??"unknown")} — ${String($.message??"")}`})}for(let P of S.slice(0,6)){let $=P,we=`Lock ${String($.resource_key??$.name??"?")} [${String($.mode??"locked")}]`;ae.push({tone:"muted",text:we})}let te=v.map(P=>{let $=P,we=String($.task_id??"unknown"),ce=String($.priority??"fg"),J=Math.round(K($.elapsed_ms));return{taskId:we,prio:ce,elapsed:J}}),He=E+O,ve="";te.length>0?ve=te[0].taskId:O>0?ve="queued":k?ve="reloading":g!=="READY"?ve=g.toLowerCase():_>0&&(ve="background");let _e=te.map((P,$)=>`${$+1}. ${P.taskId} [${P.prio}] ${P.elapsed}ms`);E>te.length&&_e.push(`… +${E-te.length} more active`),O>0&&_e.push(`Queued background events: ${O}`);let ze=_e.length>0?_e.join(`
`):k?"Daemon is reloading modules.":g!=="READY"?`Daemon phase: ${g}`:_>0?`Active daemon turns: ${_}`:"No active or queued tasks.",je=H.map(P=>{let $=P,we=String($.group??$.venv_group??"worker"),ce=K($.pid),J=K($.rss_mb).toFixed(1),V=K($.peak_rss_mb).toFixed(0),Se=K($.recycle_count);return{group:we,meta:`${ce} · ${J}M/${V}M${Se>0?` r${Se}`:""}`}}),bt=Z.map(P=>{let $=P.next_due_in_sec===null?"":` · ${mt(P.next_due_in_sec)}`,we=P.in_flight?"RUN":P.enabled?"ON":"OFF";return{taskId:P.task_id,enabled:P.enabled,meta:`${we} ${Math.round(P.interval_sec)}s${$}`}});return{connectionState:t,busyAction:n,online:!0,badgeText:Q,badgeTone:Y,pidPort:`${e.pid}:${e.port}`,ttlText:Ge,ttlPercent:be,memoryValue:`${K(e.daemon_rss_mb).toFixed(1)} MiB`,memorySub:ye,uptimeValue:mt(K(e.uptime_sec)),uptimeSub:String(e.boot_id||"").slice(0,8),tasksValue:String(K(e.tasks_handled)),healthValue:R.length>0?"DEGRADED":y>0?"ERROR":b?"QUIESCED":"OK",healthSub:`${S.length}L · ${y}E`,healthTone:R.length>0||y>0?"red":b?"yellow":"",inFlightCount:He,inFlightTask:ve,inFlightTooltip:ze,alerts:ae,workers:je,schedules:bt,perfRows:l,logs:r,uriSpaces:c}}var Ft=`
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
.title-line.clickable { cursor: pointer; }
.title-line.clickable:hover { color: var(--vscode-textLink-foreground); }
.breadcrumb {
  display: inline-flex; align-items: center; gap: 5px;
  font-size: 11px; color: var(--vscode-descriptionForeground);
  cursor: pointer; min-width: 0; flex: 1;
}
.breadcrumb > span.bc-txt { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.breadcrumb:hover { color: var(--vscode-textLink-foreground); text-decoration: underline; }
.prog-row { display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 11px; margin-top: 3px; }
.prog-row.aligned { padding-left: 19px; }
.bar-svg { display: block; width: 100%; height: 3px; margin-top: 3px; }
.bar-bg { fill: rgba(128,128,128,0.22); }
.bar-fg { fill: var(--vscode-testing-iconPassed, #3fb950); }
.bar-fg.tone-blue { fill: var(--vscode-textLink-foreground, #3794ff); }
.bar-fg.tone-yellow { fill: var(--vscode-list-warningForeground, #cca700); }
.bar-fg.tone-red { fill: var(--vscode-testing-iconFailed, #f14c4c); }
.bar-fg.tone-muted { fill: rgba(128,128,128,0.35); }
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
`,Ln=`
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
`;function Wo(t){return`<!DOCTYPE html>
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
${Ln}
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
</html>`}function Jo(t){return`<!DOCTYPE html>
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

    if (p.alerts.length > 0) {
      html += '<details data-key="alerts"' + (isOpen("alerts", false) ? " open" : "") + '>'
        + '<summary>' + chevSvg() + '<span>Diagnostics &amp; Locks</span><span class="muted ml-auto tabnum">' + p.alerts.length + '</span></summary>'
        + '<div class="drawer-body">';
      for (const al of p.alerts) {
        html += '<div class="alert-bar tone-' + esc(al.tone) + '">' + esc(al.text) + '</div>';
      }
      html += '</div></details>';
    }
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
</html>`}function Uo(t,e){let n=new Map;t&&(n.set("__header__",{id:"__header__",label:t.title,command:t.command??null,resource_uri:t.resource_uri??null,resource_kind:t.resource_kind??"",action_ids:t.action_ids??[],action_args:t.action_args??{}}),t.breadcrumb_label&&n.set("__breadcrumb__",{id:"__breadcrumb__",label:t.breadcrumb_label,command:t.breadcrumb_command??null,resource_uri:t.breadcrumb_resource_uri??t.breadcrumb_command?.target_uri??null,resource_kind:"file"}));let s=r=>{for(let a of r)n.set(a.id,a),Array.isArray(a.children)&&a.children.length>0&&s(a.children)};return s(e),n}function Go(t,e){return`<!DOCTYPE html>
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
const VIEW_ID = ${JSON.stringify(e)};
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
      html += '<div class="prog-row' + (alignWithIco ? ' aligned' : '') + '">'
        + '<span class="mono-sub">' + esc(hc.progress_label || "") + '</span>'
        + '<span class="mono-sub">' + hc.progress_done + ' / ' + hc.progress_total + '</span>'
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
</html>`}var Ho=q(require("node:crypto"));function jn(t){return["--cold","--json","config","inspect","--",t]}function Bn(t,e,n,s){return["--cold","--json","config","set",...s?["--local"]:[],"--",t,e,JSON.stringify(n)]}function Fn(t,e){return["--cold","--json","config","unset","--local","--",t,e]}function Le(t,e,n,s){if(!t||typeof t!="object"||Array.isArray(t)||n>16)return!1;let r=t;if(r.writeOnly===!0||r["x-yscb-secret"]===!0)return!0;if(typeof r.$ref=="string"){let a=r.$ref;if(!s.has(a)){let c=/^#\/(?:\$defs|definitions)\/(.+)$/.exec(a),l=e.$defs??e.definitions;if(c&&l&&typeof l=="object"&&Object.prototype.hasOwnProperty.call(l,c[1])){let p=new Set(s);if(p.add(a),Le(l[c[1]],e,n+1,p))return!0}}}for(let a of["properties","patternProperties"]){let c=r[a];if(c&&typeof c=="object"&&!Array.isArray(c)){for(let l of Object.values(c))if(Le(l,e,n+1,s))return!0}}for(let a of["additionalProperties","items"]){let c=r[a];if(c&&typeof c=="object"){if(Array.isArray(c)){for(let l of c)if(Le(l,e,n+1,s))return!0}else if(Le(c,e,n+1,s))return!0}}for(let a of["anyOf","oneOf","allOf"]){let c=r[a];if(Array.isArray(c)){for(let l of c)if(Le(l,e,n+1,s))return!0}}return!1}function zo(t,e){if(!t||typeof t!="object")return!1;let n=t.properties;return!n||typeof n!="object"||Array.isArray(n)||!Object.prototype.hasOwnProperty.call(n,e)?!1:Le(n[e],t,0,new Set)}async function Wt(t){if(t.rpc.getState()==="ONLINE"){let s=await t.rpc.callTask("core.config.inspect",{module:t.modId},{priority:"background",allowConditional:!1}),r=ke(s),a=Je(r,"data")??r;if(a)return{mode:"online",data:a}}if(t.loadLocalWhileSleeping){let s=await t.headless.run(jn(t.modId),!1),r=JSON.parse(s.stdout);if("ok"in r&&r.ok!==!0){let l=r.error,p=typeof l?.message=="string"?l.message:"Cold config inspect failed.";throw new Error(p)}let a=r.value&&typeof r.value=="object"&&!Array.isArray(r.value)?r.value:void 0;return{mode:"cold_local",data:a?.data??a??r.data??r}}let{schema:e,projectLayer:n}=To(t.realProjectRoot,t.realYscbRoot,t.modId);return{mode:"offline",data:{module:t.modId,effective:n,schema:e,project_layer:n,local_layer:void 0,configured_local_secrets:void 0}}}async function Jt(t){if(t.isSecret){if(t.typedValue===""||t.typedValue===null)return{skipped:!0,transport:"none"};t.rpc.getState()!=="ONLINE"&&(t.onStatus?.("Starting daemon to store secret securely..."),await t.headless.run(["--json","daemon","start"],!1),await t.rpc.waitForOnline(t.wakeTimeoutMs??1e4))}if(t.isSecret||t.rpc.getState()==="ONLINE"){let e=await t.rpc.callTask("core.config.set",{module:t.modId,key:t.key,value:JSON.stringify(t.typedValue),local:t.isSecret||t.local},{priority:"foreground",allowConditional:!0});return ke(e),{transport:"rpc"}}return await t.headless.run(Bn(t.modId,t.key,t.typedValue,t.local),!1),{transport:"cold_cli"}}async function Ut(t){if(t.rpc.getState()==="ONLINE"){let e=await t.rpc.callTask("core.config.unset",{module:t.modId,key:t.key,local:!0},{priority:"foreground",allowConditional:!0});return ke(e),{transport:"rpc"}}return await t.headless.run(Fn(t.modId,t.key),!1),{transport:"cold_cli"}}function Ue(){return Ho.randomBytes(16).toString("base64url")}function Yo(t,e,n){let s=JSON.stringify(n).replace(/</g,"\\u003c").replace(/>/g,"\\u003e"),r=e.replace(/[<>&"']/g,"");return`<!DOCTYPE html>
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
</html>`}function qo(t){return{run:(e,n=!1)=>{let s=t.resolvePy();return xo({pythonExe:s.executable,launcherFlags:s.launcherFlags,realYscbEntryPath:t.realYscbEntryPath,realHostDir:t.realHostDir,argv:e,agentEnvPrefixes:t.agentEnvPrefixes,isSecret:n})}}}var gt=class{constructor(e=new Set){this.allowedActionIds=e}emitter=new d.EventEmitter;onDidChangeTreeData=this.emitter.event;nodes=[];setNodes(e){this.nodes=e,this.emitter.fire()}getTreeItem(e){let s=Array.isArray(e.children)&&e.children.length>0?e.expanded?d.TreeItemCollapsibleState.Expanded:d.TreeItemCollapsibleState.Collapsed:d.TreeItemCollapsibleState.None,r=new d.TreeItem(e.label,s);if(r.id=e.id,r.description=e.description,r.tooltip=e.tooltip||e.description||e.label,e.icon){let c={green:"testing.iconPassed",yellow:"list.warningForeground",red:"testing.iconFailed",blue:"textLink.foreground",muted:"disabledForeground"},l=e.icon_color?c[e.icon_color]:void 0;r.iconPath=l?new d.ThemeIcon(e.icon,new d.ThemeColor(l)):new d.ThemeIcon(e.icon)}e.command&&(r.command={command:"yscb._dispatchNodeCommand",title:e.label,arguments:[e.command]});let a=Io(e,this.allowedActionIds);return a&&(r.contextValue=a),r}getChildren(e){return e?e.children??[]:this.nodes}dispose(){this.emitter.dispose()}};function ht(t){try{return Xo.createHash("sha256").update(he.readFileSync(t)).digest("hex")}catch{return null}}function Vn(t){let e=d.window.createOutputChannel("YS-Codebase");t.subscriptions.push(e);let n=t.extensionPath,s=j.join(n,"yscb-workspace.json"),r=Ae(s),a=d.workspace.workspaceFolders?.[0];if(!r||!a){e.appendLine("[yscb] Missing yscb-workspace.json or workspace folder; standing by.");return}let c=ht(j.join(n,"package.json")),l=ht(j.join(n,"dist","extension.js")),p="",b=o=>{let i=o!==void 0?o:Ae(s);if(!i)return;let u=ht(j.join(n,"package.json")),f=ht(j.join(n,"dist","extension.js")),h=c!==null&&u!==null&&u!==c||l!==null&&f!==null&&f!==l,m=u!==null&&u!==i.package_json_sha256||f!==null&&f!==i.extension_bundle_sha256;if(h||m){let C=`${u??""}:${f??""}:${i.package_json_sha256}:${i.extension_bundle_sha256}`;if(C===p)return;p=C,e.appendLine("[yscb] Extension manifest or bundle updated on disk; reload window recommended."),d.window.showInformationMessage("YSCB workspace extension updated. Reload window to apply.","Reload Window").then(x=>{x==="Reload Window"&&d.commands.executeCommand("workbench.action.reloadWindow")})}};b();let g=he.realpathSync.native(a.uri.fsPath),k=he.realpathSync.native(j.resolve(g,r.host_dir_rel)),v=he.realpathSync.native(j.resolve(g,r.yscb_root_rel)),E=j.resolve(g,r.yscb_entry_rel),O=j.join(v,".cache","daemon","daemon.json"),_={realProjectRoot:g,realHostDir:k,realYscbRoot:v,uriMounts:r.uri_mounts??{project:"."}},W=new ot,R=()=>{let o=d.workspace.getConfiguration("python").get("defaultInterpreterPath")??"";return W.resolve(k,r.python_executable_hint,o)},F=qo({resolvePy:R,realYscbEntryPath:E,realHostDir:k,agentEnvPrefixes:r.agent_env_prefixes??[]}),y=new at(O,v,k,o=>e.appendLine(`[rpc] ${o}`));t.subscriptions.push({dispose:()=>y.dispose()});let S=new pt;t.subscriptions.push({dispose:()=>S.dispose()});let H=new ft,Z=new Map,Q=o=>{if(!o||typeof o!="object")return;let i=o;if(typeof i.yscbViewId=="string"&&typeof i.yscbNodeId=="string")return Z.get(i.yscbViewId)?.get(i.yscbNodeId);if(typeof i.id=="string"&&typeof i.label=="string")return o},Y=null,ge=!1,Ge=!1,be=null,Re=o=>{be&&(clearTimeout(be),be=null),Ge!==o&&(Ge=o,d.commands.executeCommand("setContext","yscb.daemonHover",o))};d.commands.executeCommand("setContext","yscb.daemonHover",!1);let ye=null,ae=!1,te=null,He="",ve="",_e=(o=!1)=>{if(te){if(Y&&ge){let i=te,u=JSON.stringify([i.online,i.pidPort,i.uptimeValue,i.badgeText,i.badgeTone,i.memorySub,i.memoryValue,i.healthSub,i.healthTone,i.healthValue,i.tasksValue,i.inFlightTask,i.inFlightCount,i.inFlightTooltip]);(o||u!==He)&&(He=u,Y.webview.postMessage({type:"daemonState",payload:te}))}if(ye&&ae){let i=te,u=JSON.stringify([i.online,i.alerts,i.workers,i.schedules,i.perfRows,i.logs,i.uriSpaces]);(o||u!==ve)&&(ve=u,ye.webview.postMessage({type:"daemonState",payload:te}))}}},ze=async()=>{},je=()=>{},bt={resolveWebviewView(o){Y=o,ge=!1,o.webview.options={enableScripts:!0},o.webview.html=Wo(Ue()),o.webview.onDidReceiveMessage(i=>{if(i?.type==="ready")ge=!0,_e(!0);else if(i?.type==="hover")if(i.active===!0)Re(!0);else{be&&clearTimeout(be);let u=i.towardHeader===!0?2500:150;be=setTimeout(()=>{be=null,Re(!1)},u)}}),o.onDidChangeVisibility(()=>{je(),o.visible?S.triggerNow("builtin:daemon"):Re(!1)}),o.onDidDispose(()=>{Re(!1),Y===o&&(Y=null,ge=!1)}),je()}},P={resolveWebviewView(o){ye=o,ae=!1,o.webview.options={enableScripts:!0},o.webview.html=Jo(Ue()),o.webview.onDidReceiveMessage(async i=>{i?.type==="ready"?(ae=!0,_e(!0),S.triggerNow("builtin:daemon")):i?.type==="openUri"&&typeof i.uri=="string"&&await ze({kind:"open_file",target_uri:i.uri})}),o.onDidChangeVisibility(()=>{o.visible&&S.triggerNow("builtin:daemon")}),o.onDidDispose(()=>{ye===o&&(ye=null,ae=!1)})}},$=new gt(new Set(["hide_module","unhide_module"]));t.subscriptions.push(d.window.registerWebviewViewProvider("yscb.daemonRuntime",bt,{webviewOptions:{retainContextWhenHidden:!1}}),d.window.registerWebviewViewProvider("yscb.daemonProfiling",P,{webviewOptions:{retainContextWhenHidden:!1}}),$);let we=d.window.createTreeView("yscb.modulesConfig",{treeDataProvider:$}),ce=d.window.createStatusBarItem(d.StatusBarAlignment.Left,100);ce.command="workbench.view.extension.yscb-explorer",ce.show(),t.subscriptions.push(we,ce);let J=null,V=new Set(Array.isArray(r.hidden_modules)?r.hidden_modules:[]),Se=new Set(V),Me=0,Be=0,Ht=Promise.resolve(),Qo=new dt(v),yt=new nt(v),Ye=[],vt=[],wt=[],Te=()=>{},le=null,xt=new Map;t.subscriptions.push(d.window.onDidCloseTerminal(o=>{let i=xt.get(o);i!==void 0&&(xt.delete(o),o.exitStatus&&o.exitStatus.code&&o.exitStatus.code!==0&&d.window.showWarningMessage(`YSCB task '${i}' exited with code ${o.exitStatus.code}.`),S.triggerNow("builtin:daemon"))}));let qe=(o,i)=>{let u=R(),f=process.platform==="win32"?"windows":process.platform==="darwin"?"osx":"linux",h=d.workspace.getConfiguration("terminal.integrated").get(`env.${f}`)??{},m=d.window.createTerminal({name:`YSCB: ${o}`,shellPath:u.executable,shellArgs:[...u.launcherFlags,E,...i],cwd:k,env:wo(process.env,h,r.agent_env_prefixes??[])});xt.set(m,o),m.show(!1)},zt=async o=>{let i=d.window.createWebviewPanel(`yscbConfig.${o}`,`YSCB Config: ${o}`,d.ViewColumn.Active,{enableScripts:!0,retainContextWhenHidden:!1}),u=!1;i.onDidDispose(()=>{u=!0});let f=w=>{u||i.webview.postMessage(w)},h=Ue(),m;try{m=await Wt({modId:o,rpc:y,realProjectRoot:g,realYscbRoot:v,headless:F})}catch(w){u||i.dispose(),d.window.showErrorMessage(w instanceof Error?w.message:String(w));return}if(u)return;let C=m.mode==="cold_local",x=m.data.schema,T=(w,M)=>{o==="vscode-support"&&w==="hidden_modules"&&Array.isArray(M.data.effective?.hidden_modules)&&(V=new Set(M.data.effective.hidden_modules.filter(U=>typeof U=="string")),Se=new Set(V),Te())},B=async w=>{let M=await Wt({modId:o,rpc:y,realProjectRoot:g,realYscbRoot:v,loadLocalWhileSleeping:(C||w)&&y.getState()!=="ONLINE",headless:F});return M.mode==="cold_local"&&(C=!0),M.data.schema&&(x=M.data.schema),M};i.webview.html=Yo(h,o,m),i.webview.onDidReceiveMessage(async w=>{if(!u)try{if(w.type==="loadLocal"){C=!0;let M=await B(!0);f({type:"state",payload:M})}else if(w.type==="save"&&typeof w.key=="string"){let M=zo(x,w.key)||!!w.isSecret,U=M||!!w.local;await Jt({modId:o,key:w.key,typedValue:w.value,local:U,isSecret:M,rpc:y,headless:F,onStatus:de=>f({type:"status",text:de})});let oe=await B(U);T(w.key,oe),f({type:"state",payload:oe})}else if(w.type==="clearSecret"&&typeof w.key=="string"){if(await d.window.showWarningMessage(`Clear local secret '${o}.${w.key}'?`,{modal:!0},"Clear")!=="Clear"||u)return;await Ut({modId:o,key:w.key,rpc:y,headless:F});let U=await B(!0);f({type:"state",payload:U})}else if(w.type==="unsetLocal"&&typeof w.key=="string"){await Ut({modId:o,key:w.key,rpc:y,headless:F});let M=await B(!0);T(w.key,M),f({type:"state",payload:M}),f({type:"status",text:`Reset '${w.key}' local override.`})}}catch(M){let U=M instanceof Error?M.message:String(M);f({type:"status",text:`Error: ${U}`})}})},Ce=async(o,i,u)=>{if(i)try{let f=ie(i,_,!1);if(!f.exists){d.window.showInformationMessage(`File does not exist yet: ${f.relPath}`);return}let h=d.Uri.file(f.realPath);if(o==="open_file"){let m=await d.workspace.openTextDocument(h),C=await d.window.showTextDocument(m);if(typeof u=="number"&&u>=1){let x=new d.Position(u-1,0);C.selection=new d.Selection(x,x),C.revealRange(new d.Range(x,x))}}else if(o==="open_preview")if(f.realPath.toLowerCase().endsWith(".md"))await d.commands.executeCommand("markdown.showPreview",h);else{let m=await d.workspace.openTextDocument(h);await d.window.showTextDocument(m)}else if(o==="open_preview_side")if(f.realPath.toLowerCase().endsWith(".md"))await d.commands.executeCommand("markdown.showPreviewToSide",h);else{let m=await d.workspace.openTextDocument(h);await d.window.showTextDocument(m,d.ViewColumn.Beside)}else if(o==="reveal_in_explorer")await d.commands.executeCommand("revealInExplorer",h);else if(o==="copy_relative_path"){let m=j.relative(g,f.realPath).replace(/\\/g,"/");await d.env.clipboard.writeText(m||".")}else o==="copy_path"&&await d.env.clipboard.writeText(f.realPath)}catch(f){d.window.showErrorMessage(f instanceof Error?f.message:String(f))}},Ke=async o=>{try{if(o.kind==="open_file"&&o.target_uri)await Ce(o.preview===!0?"open_preview":"open_file",o.target_uri,o.line);else if(o.kind==="open_git_diff"&&o.target_uri){let i=ie(o.target_uri,_,!0),u=d.Uri.file(i.realPath);try{await d.commands.executeCommand("git.openChange",u)}catch{if(!i.exists){d.window.showInformationMessage(`File does not exist yet: ${i.relPath}`);return}let f=await d.workspace.openTextDocument(u);await d.window.showTextDocument(f)}}else if(o.kind==="open_diff"&&o.left_uri&&o.right_uri){let i=ie(o.left_uri,_,!1),u=ie(o.right_uri,_,!1);if(!i.exists||!u.exists){d.window.showInformationMessage(`File does not exist yet: ${i.exists?u.relPath:i.relPath}`);return}await d.commands.executeCommand("vscode.diff",d.Uri.file(i.realPath),d.Uri.file(u.realPath),`${i.relPath} ↔ ${u.relPath}`)}else if(o.kind==="open_config"&&o.target_module)await zt(o.target_module);else if(o.kind==="run_task"&&o.task_id){let i=yt.lookup(o.task_id);qe(o.task_id,it(o.task_id,o.args,i))}else if(o.kind==="pick_and_run"&&o.task_id&&o.pick_arg_key&&Array.isArray(o.pick_items)){let i=await d.window.showQuickPick(o.pick_items.map(h=>({label:h.label,description:h.description,value:h.value})),{placeHolder:o.pick_placeholder||"Select option"});if(!i)return;let u={...o.args??{},[o.pick_arg_key]:i.value},f=yt.lookup(o.task_id);qe(o.task_id,it(o.task_id,u,f))}}catch(i){d.window.showErrorMessage(i instanceof Error?i.message:String(i))}};ze=Ke,t.subscriptions.push(d.commands.registerCommand("yscb._dispatchNodeCommand",Ke));let Yt="",qt="",Kt=null,Xt=null,Qt=o=>{if(!Y)return;Y.description=void 0;let i=Y.visible?"Daemon & Runtime":o;Y.title!==i&&(Y.title=i)};je=()=>{let o=Bt(y.getState(),le,J);Qt(o.collapsedTitle)};let Ee=()=>{let o=y.getState(),i=o==="ONLINE";Xt!==i&&(Xt=i,d.commands.executeCommand("setContext","yscb.daemonOnline",i));let u=Bt(o,le,J);if(Qt(u.collapsedTitle),u.text!==Yt&&(Yt=u.text,ce.text=u.text),u.tooltip!==qt){qt=u.tooltip;let f=new d.MarkdownString(u.tooltip,!0);f.isTrusted=!0,ce.tooltip=f}u.severity!==Kt&&(Kt=u.severity,ce.backgroundColor=u.severity==="error"?new d.ThemeColor("statusBarItem.errorBackground"):u.severity==="warning"?new d.ThemeColor("statusBarItem.warningBackground"):void 0)},kt=()=>{let o=j.join(g,".vscode","schemas","config"),i=new Set(["core"]);try{for(let m of he.readdirSync(o))m.endsWith(".schema.json")&&i.add(m.slice(0,-12))}catch{}let u=new Set;for(let m of r.contributes?.views??[])u.add(m.owner);for(let m of r.contributes?.status_bar??[])u.add(m.owner);for(let m of r.contributes?.diagnostics??[])u.add(m.owner);let f=new Set([...i,...u,...V]),h=Array.from(f).sort();$.setNodes(h.map(m=>{let C=me(m),x=!C&&V.has(m),T=i.has(m),B=!C&&(u.has(m)||x);return{id:`mod:${m}`,label:m,description:x?"hidden":"",tooltip:T?`Click to open Config GUI for ${m}`:`${m} (UI module)`,icon:x?"eye-closed":"settings-gear",icon_color:x?"muted":"",command:T?{kind:"open_config",target_module:m}:null,action_ids:B?[x?"unhide_module":"hide_module"]:[],action_args:B?{hide_module:{module:m},unhide_module:{module:m}}:void 0}}))},Zt=!1,_t=()=>{},eo=[],to={latestDaemonLogUri:null,latestPerfLogUri:null},Fe=async(o,i,u)=>{H.recordSelfDispatch();try{return await y.callTask(o,i,u)}catch(f){let h=f instanceof Error?f.message:String(f);throw!h.includes("RPC_TIMEOUT")&&!h.includes("TASK_FAILED")&&H.cancelSelfDispatch(),f}},Zo=async()=>{if(y.getState()==="ONLINE")try{le=await y.queryStatus()}catch{le=null}else le=null,H.reset();le&&H.observeSnapshot(le.boot_id,le.tasks_handled)&&_t(),Ee();let o=!!(ye&&ye.visible);if(!Zt||Y&&Y.visible||o){if(Zt=!0,o){let i=Qo.scan();to={latestDaemonLogUri:Lt(v,"daemon"),latestPerfLogUri:i.latestPerfLogUri},eo=Do(le?.profiler_summary,i.entries)}te=Vo(y.getState(),le,J,eo,to,_.uriMounts),_e()}};S.register("builtin:daemon",Zo,!0);let St=null,oo=new WeakSet,Xe=()=>{for(let o of Ye)o.includeGitChanges&&S.scheduleDebounced(o.viewId)},no=o=>{oo.has(o)||(oo.add(o),t.subscriptions.push(o.state.onDidChange(Xe)))},en=async()=>{let o=d.extensions.getExtension("vscode.git");if(o)try{let u=(o.isActive?o.exports:await o.activate())?.getAPI?.(1);if(!u)return;St=u;for(let f of u.repositories??[])no(f);t.subscriptions.push(u.onDidOpenRepository(f=>{no(f),Xe()}),u.onDidCloseRepository(()=>Xe())),Xe()}catch{}},tn=o=>o===7||o===1?{badge:"U",badgeColor:"green"}:o===6||o===2?{badge:"D",badgeColor:"red"}:o===3?{badge:"R",badgeColor:"blue"}:o>=12&&o<=16?{badge:"!",badgeColor:"red"}:{badge:"M",badgeColor:"yellow"},on=()=>{if(!St)return[];let o=new Map;for(let i of St.repositories??[]){let u=[...i.state.mergeChanges??[],...i.state.workingTreeChanges??[],...i.state.indexChanges??[]];for(let f of u){if(!f?.uri?.fsPath)continue;let h=j.relative(g,f.uri.fsPath).replace(/\\/g,"/");if(!(!h||h.startsWith("..")||j.isAbsolute(h))&&!o.has(h)){let m=tn(f.status);o.set(h,{relPosixPath:h,...m})}}}return Array.from(o.values())},nn=o=>{let i=[];for(let u of o??[])try{let f=ie(u,_,!0),h=j.relative(g,f.realPath).replace(/\\/g,"/");h&&!h.startsWith("..")&&i.push(h)}catch{}return i},rn=o=>{let i=new Set(o.item_actions.map(L=>L.id)),u=o.render_mode==="dashboard",f=o.include_git_changes===!0,h=f?nn(o.git_changes_exclude_uris):[],m=null,C=null,x=null,T=!1,B=null,w=null,M=()=>{x&&T&&C&&x.webview.postMessage({type:"viewState",payload:C})};if(u){let L={resolveWebviewView(D){x=D,T=!1,D.webview.options={enableScripts:!0},D.webview.html=Go(Ue(),o.view_id),D.webview.onDidReceiveMessage(async ne=>{if(ne?.type==="ready")T=!0,M();else if(ne?.type==="clickNode"&&typeof ne.nodeId=="string"){let ee=Z.get(o.view_id)?.get(ne.nodeId);ee?.command&&await Ke(ee.command)}}),D.onDidChangeVisibility(()=>{S.setVisible(o.view_id,D.visible),D.visible&&M()}),D.onDidDispose(()=>{x===D&&(x=null,T=!1)}),S.setVisible(o.view_id,D.visible),S.triggerNow(o.view_id)}};t.subscriptions.push(d.window.registerWebviewViewProvider(o.view_id,L,{webviewOptions:{retainContextWhenHidden:!1}}))}else B=new gt(i),w=d.window.createTreeView(o.view_id,{treeDataProvider:B}),t.subscriptions.push(B,w),w.onDidChangeVisibility(L=>S.setVisible(o.view_id,L.visible));Ye.push({owner:o.owner,viewId:o.view_id,includeGitChanges:f,clearView:()=>{B&&w?(B.setNodes([]),w.message=void 0):(Z.delete(o.view_id),C={header_card:null,nodes:[],empty_message:"",context_map:{}},M())},resetDedup:()=>{m=null}});let U=`yscb.viewCache.${o.view_id}`,oe=async()=>{let L=null,D=!1;if(y.getState()==="ONLINE")try{let I=await Fe(o.provider_task,{},{priority:"background",allowConditional:!1}),re=ke(I);re&&typeof re=="object"&&!Array.isArray(re)&&(L=re,D=!0)}catch(I){e.appendLine(`[view:${o.view_id}] ${I instanceof Error?I.message:String(I)}`)}else o.offline_snapshot_uri&&(L=It(o.offline_snapshot_uri,_,I=>e.appendLine(`[view:${o.view_id}] ${I}`)));if(!me(o.owner)&&V.has(o.owner))return;L||(L=t.workspaceState.get(U)??null);let ne=L?$o(L):[],ee=f?Bo(ne,jo(on(),h)):ne,A={header_card:L?.header_card??null,nodes:ee,empty_message:L?.empty_message??""},N=JSON.stringify(A);if(N!==m){if((D||o.offline_snapshot_uri)&&L)try{await t.workspaceState.update(U,L)}catch(I){e.appendLine(`[view:${o.view_id}] cache persist failed: ${I instanceof Error?I.message:String(I)}`)}if(m=N,u){let I=Uo(A.header_card,ee);Z.set(o.view_id,I);let re={};for(let[Ve,ue]of I.entries()){let We=Lo(o.view_id,Ve,ue,i);We&&(re[Ve]=We)}C={...A,context_map:re},M()}else B&&w&&(B.setNodes(ee),w.message=ee.length===0&&L?.empty_message?L.empty_message:void 0)}};S.register(o.view_id,oe,u?!1:!!w?.visible);let de=(L,D)=>{t.subscriptions.push(d.commands.registerCommand(L,async ne=>{let ee=Q(ne);if(D.confirm_message&&await d.window.showWarningMessage(D.confirm_message,{modal:!0},"Confirm")!=="Confirm")return;let A={...D.default_args,...ee?.action_args?.[D.id]??{}};if(D.local_command){let N=typeof A.target_uri=="string"&&A.target_uri.trim()?A.target_uri.trim():fe(ee)?.uri,I=typeof A.line=="number"?A.line:ee?.command?.line;await Ce(D.local_command,N,I);return}if(D.task_id){if(D.security_tier==="safe"&&!D.interactive_tty&&!D.confirm_message&&!D.run_in_terminal&&y.getState()==="ONLINE")try{let N=await Fe(D.task_id,A,{priority:"foreground",allowConditional:!1});if(N.ok!==!0){let I=N.error&&typeof N.error=="object"&&!Array.isArray(N.error)?N.error:null;throw new Error(typeof I?.message=="string"?I.message:`Action '${D.title}' failed.`)}S.triggerNow(o.view_id);for(let I of wt)I.owner===o.owner&&S.triggerNow(I.providerId);for(let I of vt)I.owner===o.owner&&S.triggerNow(I.providerId);return}catch(N){d.window.showErrorMessage(N instanceof Error?N.message:String(N));return}qe(D.task_id,it(D.task_id,A,D))}}))};for(let L of o.header_actions)de(`yscb.action.${o.owner}.${o.id}.hdr.${L.id}`,L);for(let L of o.item_actions)de(`yscb.action.${o.owner}.${o.id}.item.${L.id}`,L)};for(let o of r.contributes?.views??[])rn(o);for(let o of r.contributes?.status_bar??[]){let i=o.alignment==="right"?d.StatusBarAlignment.Right:d.StatusBarAlignment.Left,u=d.window.createStatusBarItem(i,o.priority);t.subscriptions.push(u),vt.push({owner:o.owner,providerId:`sb:${o.id}`,item:u}),S.register(`sb:${o.id}`,async()=>{let f=null;if(y.getState()==="ONLINE")try{let h=await Fe(o.provider_task,{},{priority:"background",allowConditional:!1}),m=ke(h);m&&typeof m=="object"&&!Array.isArray(m)&&(f=m)}catch(h){e.appendLine(`[sb:${o.id}] ${h instanceof Error?h.message:String(h)}`),f=null}else o.offline_snapshot_uri&&(f=It(o.offline_snapshot_uri,_,h=>e.appendLine(`[sb:${o.id}] ${h}`)));if(!me(o.owner)&&V.has(o.owner)){u.hide();return}if(!f||!f.visible){u.hide();return}u.text=f.text,u.tooltip=f.tooltip,u.backgroundColor=f.severity==="error"?new d.ThemeColor("statusBarItem.errorBackground"):f.severity==="warning"?new d.ThemeColor("statusBarItem.warningBackground"):void 0,u.command=f.command?{command:"yscb._dispatchNodeCommand",title:f.text,arguments:[f.command]}:void 0,u.show()})}for(let o of r.contributes?.diagnostics??[]){let i=d.languages.createDiagnosticCollection(`yscb.${o.id}`);t.subscriptions.push(i),wt.push({owner:o.owner,providerId:`diag:${o.id}`,col:i}),S.register(`diag:${o.id}`,async()=>{if(y.getState()==="ONLINE")try{let u=await Fe(o.provider_task,{},{priority:"background",allowConditional:!1}),f=ke(u),h=Je(f,"data")??f;if(!me(o.owner)&&V.has(o.owner)){i.clear();return}if(i.clear(),!h||!Array.isArray(h.items))return;let m=new Map,C=new Map;for(let x of h.items){let T=C.get(x.file_uri);if(T===void 0){try{T=ie(x.file_uri,_,!0).realPath}catch(de){e.appendLine(`[diag:${o.id}] Skipped invalid URI '${x.file_uri}': ${de instanceof Error?de.message:String(de)}`),T=null}C.set(x.file_uri,T)}if(T===null)continue;let B=Math.max(0,(x.line??1)-1),w=Math.max(0,(x.column??1)-1),M=x.severity==="warning"?d.DiagnosticSeverity.Warning:x.severity==="info"?d.DiagnosticSeverity.Information:d.DiagnosticSeverity.Error,U=new d.Diagnostic(new d.Range(B,w,B,w+1),x.message,M);U.code=x.code;let oe=m.get(T)??[];oe.push(U),m.set(T,oe)}for(let[x,T]of m.entries())i.set(d.Uri.file(x),T)}catch(u){e.appendLine(`[diag:${o.id}] ${u instanceof Error?u.message:String(u)}`)}})}Te=()=>{let o=new Set;for(let i of Ye){let u=!me(i.owner)&&V.has(i.owner);o.has(i.owner)||(o.add(i.owner),d.commands.executeCommand("setContext",`yscb.hidden.${i.owner}`,u)),S.setSuspended(i.viewId,u),u&&(i.resetDedup(),i.clearView())}for(let i of vt){let u=!me(i.owner)&&V.has(i.owner);S.setSuspended(i.providerId,u),u&&i.item.hide()}for(let i of wt){let u=!me(i.owner)&&V.has(i.owner);S.setSuspended(i.providerId,u),u&&i.col.clear()}kt()};let ro=(o,i)=>{let u=o?.action_args?.[i?"hide_module":"unhide_module"]?.module??(o?.id?.startsWith("mod:")?o.id.slice(4):void 0);if(!u||me(u))return;let f;try{f=Fo(Array.from(V),u,i)}catch(m){d.window.showErrorMessage(m instanceof Error?m.message:String(m));return}V=new Set(f),Te();let h=++Be;Me+=1,Ht=Ht.then(async()=>{h===Be&&(await Jt({modId:"vscode-support",key:"hidden_modules",typedValue:f,local:!0,isSecret:!1,rpc:y,headless:F}),Se=new Set(f))}).catch(m=>{h===Be&&(V=new Set(Se),Te()),d.window.showErrorMessage(m instanceof Error?m.message:String(m))}).finally(()=>{Me=Math.max(0,Me-1)})},Ct=async o=>{let i=Lt(v,o);if(!i){d.window.showInformationMessage(`No .jsonl log file found yet under cache://logs/${o}/.`);return}await Ke({kind:"open_file",target_uri:i})},Oe=null,sn=()=>{if(Oe){Oe.show(!1);return}let o="\x1B[36myscb>\x1B[0m ",i=new d.EventEmitter,u=new lt(v),f=new ct,h=[],m=0,C="",x=!1,T=null,B=[],w=null,M=null,U=!1,oe=()=>{i.fire(`\r\x1B[2K${o}${C}`)},de=A=>{if(!f.isSelfPid(A.pid)&&!(!x&&A.caller_mode==="event")){if(T){B.push(A);return}i.fire(`\r\x1B[2K${$t(A)}${o}${C}`)}},L=()=>{if(B.length===0)return;let A=B;B=[];for(let N of A)!f.isSelfPid(N.pid)&&(x||N.caller_mode!=="event")&&i.fire($t(N))},D=()=>{if(!U){f.prune();for(let A of u.pollNewRecords())de(A)}},ne=A=>{let N=A.trim();if(i.fire(`\r
`),!N){i.fire(o);return}if((h.length===0||h[h.length-1]!==N)&&(h.push(N),h.length>100&&h.shift()),m=h.length,N==="clear"||N===":clear"){i.fire(`\x1B[2J\x1B[H${o}`);return}if(N===":events"){x=!x,i.fire(`\x1B[90mBackground [EVENT] logs: ${x?"ON":"OFF"}\x1B[0m\r
${o}`);return}if(N===":help"){i.fire(["\x1B[1mYSCB Console Commands:\x1B[0m",`  <mod> <cmd> [args...]   Run any yscb command directly (e.g. 'aw plan status', 'ast grep "foo"')`,"  :events                 Toggle background [EVENT] activity lines (currently "+(x?"ON":"OFF")+")","  clear / :clear / Ctrl+L Clear screen","  Ctrl+C                  Cancel running command or clear line",""].join(`\r
`)+o);return}let I=Po(N);if(I.error){i.fire(`\x1B[31m${I.error}\x1B[0m\r
${o}`);return}if(I.argv.length===0){i.fire(o);return}let re;try{re=R()}catch(z){i.fire(`\x1B[31m${z instanceof Error?z.message:String(z)}\x1B[0m\r
${o}`);return}let Ve=Dt(process.env,r.agent_env_prefixes??[]);Ve.TERM="xterm-256color";let ue=Ko.spawn(re.executable,[...re.launcherFlags,E,...I.argv],{cwd:k,shell:!1,windowsHide:!0,env:Ve,stdio:["ignore","pipe","pipe"]});T=ue,f.trackStart(ue.pid);let We=new Gt.StringDecoder("utf8"),fo=new Gt.StringDecoder("utf8"),et=z=>{!U&&z&&i.fire(z.replace(/\r?\n/g,`\r
`))};ue.stdout?.on("data",z=>et(We.write(z))),ue.stderr?.on("data",z=>et(fo.write(z)));let mo=(z,ho)=>{if(T===ue){if(f.trackExit(ue.pid),U){T=null;return}et(We.end()),et(fo.end()),ho?i.fire(`\x1B[31m${ho}\x1B[0m\r
`):z&&z!==0&&i.fire(`\x1B[90m[exit ${z}]\x1B[0m\r
`);try{D()}finally{T=null}L(),i.fire(o)}};ue.on("error",z=>mo(1,`Spawn error: ${z.message}`)),ue.on("close",z=>mo(z))},ee={onDidWrite:i.event,open:()=>{u.seedToCurrentEof();let A=j.join(v,".cache","logs","perf");w=d.workspace.createFileSystemWatcher(new d.RelativePattern(A,"*.jsonl")),w.onDidCreate(D),w.onDidChange(D),M=setInterval(D,500),i.fire(`\x1B[1mYS-Codebase Console & Live Activity Stream\x1B[0m \x1B[90m(type '<mod> <cmd>' or ':help')\x1B[0m\r
${o}`)},close:()=>{U=!0,M&&clearInterval(M),M=null,w?.dispose(),w=null,T&&(T.kill(),T=null),i.dispose(),Oe=null},handleInput:A=>{if(T){A===""&&(i.fire(`^C\r
`),T.kill("SIGINT"));return}if(A==="\r"){let N=C;C="",ne(N)}else if(A==="")C="",i.fire(`^C\r
${o}`);else if(A==="\f")i.fire(`\x1B[2J\x1B[H${o}${C}`);else if(A===""||A==="\b"){let N=Array.from(C);N.length>0&&(N.pop(),C=N.join(""),oe())}else if(A==="\x1B[A")h.length>0&&m>0&&(m-=1,C=h[m],oe());else if(A==="\x1B[B")m<h.length-1?(m+=1,C=h[m]):(m=h.length,C=""),oe();else if(!A.startsWith("\x1B")){let N=A.replace(/[\r\n\x00-\x1f\x7f]/g,"");N&&(C+=N,i.fire(N))}}};Oe=d.window.createTerminal({name:"YSCB Console",pty:ee}),Oe.show(!1)};t.subscriptions.push({dispose:()=>Oe?.dispose()});let so=(o,i)=>typeof o.message=="string"?o.message:typeof o.error=="string"?o.error:typeof o.error?.message=="string"?String(o.error.message):i;t.subscriptions.push(d.commands.registerCommand("yscb.startDaemon",async()=>{if(!J){J="starting",Ee();try{await F.run(["--json","daemon","start"],!1),y.tryConnectFromDisk(!0)}catch(o){d.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{J=null,Ee()}}}),d.commands.registerCommand("yscb.reloadDaemon",async()=>{if(!(y.getState()!=="ONLINE"||J)){J="reloading",Ee();try{let o=await y.sendControl("control_reload",{modules:[]});if(o.ok===!1)throw new Error(so(o,"Daemon reload rejected."))}catch(o){d.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{J=null,Ee(),S.triggerNow("builtin:daemon")}}}),d.commands.registerCommand("yscb.stopDaemon",async()=>{if(!(y.getState()!=="ONLINE"||J)){J="stopping",Ee();try{let o=await y.sendControl("control_stop",{force:!1});if(o.ok===!1)throw new Error(so(o,"Daemon stop rejected."))}catch(o){d.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{J=null,Ee()}}}),d.commands.registerCommand("yscb.refreshAll",()=>{y.tryConnectFromDisk(!0),Ze()}),d.commands.registerCommand("yscb.openConfigGui",async()=>{let o=await d.window.showInputBox({prompt:"Module ID to configure",value:"core"});o&&o.trim()&&await zt(o.trim())}),d.commands.registerCommand("yscb.openConsole",sn),d.commands.registerCommand("yscb.syncWorkspace",()=>qe("vscode.sync",["vscode","sync"])),d.commands.registerCommand("yscb.openLatestDaemonLog",()=>Ct("daemon")),d.commands.registerCommand("yscb.hideModule",o=>ro(o,!0)),d.commands.registerCommand("yscb.unhideModule",o=>ro(o,!1)),d.commands.registerCommand("yscb.node.openInEditor",o=>{let i=Q(o);return Ce("open_file",fe(i)?.uri,i?.command?.line)}),d.commands.registerCommand("yscb.node.openPreview",o=>Ce("open_preview",fe(Q(o))?.uri)),d.commands.registerCommand("yscb.node.openPreviewSide",o=>Ce("open_preview_side",fe(Q(o))?.uri)),d.commands.registerCommand("yscb.node.revealInExplorer",o=>Ce("reveal_in_explorer",fe(Q(o))?.uri)),d.commands.registerCommand("yscb.node.copyRelativePath",o=>Ce("copy_relative_path",fe(Q(o))?.uri)),d.commands.registerCommand("yscb.node.copyPath",o=>Ce("copy_path",fe(Q(o))?.uri)),d.commands.registerCommand("yscb.daemonStatusBarMenu",async()=>{let o=y.getState()==="ONLINE",i=[{label:"$(dashboard) Focus Daemon & Runtime View",description:"Open YS-Codebase sidebar",action:"focus"},...o?[{label:"$(refresh) Reload Daemon",description:"Gracefully reload workspace modules",action:"reload"},{label:"$(debug-stop) Stop Daemon",description:"Shut down workspace daemon",action:"stop"}]:[{label:"$(play) Start Daemon",description:"Wake workspace daemon",action:"start"}],{label:"$(sync) Refresh All Views",description:"Re-query daemon and active views",action:"refresh"},{label:"$(output) Open Latest Daemon Log",description:"cache://logs/daemon/*.jsonl",action:"daemon_log"},{label:"$(graph-line) Open Latest Perf Trace",description:"cache://logs/perf/*.jsonl",action:"perf_log"}],u=await d.window.showQuickPick(i,{placeHolder:`YS-Codebase Daemon (${y.getState()})`});u&&(u.action==="focus"?await d.commands.executeCommand("workbench.view.extension.yscb-explorer"):u.action==="start"?await d.commands.executeCommand("yscb.startDaemon"):u.action==="reload"?await d.commands.executeCommand("yscb.reloadDaemon"):u.action==="stop"?await d.commands.executeCommand("yscb.stopDaemon"):u.action==="refresh"?await d.commands.executeCommand("yscb.refreshAll"):u.action==="daemon_log"?await Ct("daemon"):u.action==="perf_log"&&await Ct("perf"))}));let Qe=d.workspace.createFileSystemWatcher(new d.RelativePattern(j.dirname(O),"daemon.json")),Et=()=>y.tryConnectFromDisk();Qe.onDidCreate(Et),Qe.onDidChange(Et),Qe.onDidDelete(Et),t.subscriptions.push(Qe);let io=(o,i)=>{if(o.size!==i.size)return!1;for(let u of o)if(!i.has(u))return!1;return!0},Nt=d.workspace.createFileSystemWatcher(new d.RelativePattern(n,"yscb-workspace.json")),ao=()=>{W.invalidate(),yt.invalidate();let o=Ae(s);if(Me===0&&o&&Array.isArray(o.hidden_modules)){let i=new Set(o.hidden_modules.filter(u=>typeof u=="string"));Se=new Set(i),io(V,i)||(V=i,Te())}b(o)};Nt.onDidCreate(ao),Nt.onDidChange(ao),t.subscriptions.push(Nt);let an=j.join(g,".vscode","schemas","config"),Pt=d.workspace.createFileSystemWatcher(new d.RelativePattern(an,"*.schema.json"));Pt.onDidCreate(()=>kt()),Pt.onDidDelete(()=>kt()),t.subscriptions.push(Pt);let co=new Map,Tt=(o,i)=>{for(let u of i??[]){let f=co.get(u);if(f){f.add(o);continue}f=new Set([o]),co.set(u,f);let h=u.includes(".cache"),m=h?ko(u,v):null,C=m?new d.RelativePattern(m.baseDir,m.pattern):new d.RelativePattern(a,u),x=d.workspace.createFileSystemWatcher(C),T=B=>{let w=j.relative(g,B.fsPath).replace(/\\/g,"/");if(!Oo(w,r.yscb_root_rel,h))for(let M of f)S.scheduleDebounced(M)};x.onDidCreate(T),x.onDidChange(T),x.onDidDelete(T),t.subscriptions.push(x)}};for(let o of r.contributes?.views??[])Tt(o.view_id,o.watch_globs);for(let o of r.contributes?.status_bar??[])Tt(`sb:${o.id}`,o.watch_globs);for(let o of r.contributes?.diagnostics??[])Tt(`diag:${o.id}`,o.watch_globs);let lo=[],uo=o=>{if(o.realPath)try{let i=he.lstatSync(o.realPath);return i.isSymbolicLink()?ut(o.uri,_):i.isFile()?`${i.mtimeMs}:${i.size}`:null}catch{return null}return ut(o.uri,_)},po=(o,i,u)=>{if(!u)return;let f=null;try{f=ie(u,_,!0).realPath}catch{f=null}let h={owner:o,providerId:i,uri:u,realPath:f,lastStat:ut(u,_)};if(lo.push(h),!!f)try{let m=d.workspace.createFileSystemWatcher(new d.RelativePattern(j.dirname(f),j.basename(f))),C=()=>{h.lastStat=uo(h),y.getState()!=="ONLINE"&&S.scheduleDebounced(i)};m.onDidCreate(C),m.onDidChange(C),m.onDidDelete(C),t.subscriptions.push(m)}catch{}};for(let o of r.contributes?.views??[])po(o.owner,o.view_id,o.offline_snapshot_uri);for(let o of r.contributes?.status_bar??[])po(o.owner,`sb:${o.id}`,o.offline_snapshot_uri);_t=()=>{for(let o of r.contributes?.views??[])S.triggerNow(o.view_id);for(let o of r.contributes?.status_bar??[])S.triggerNow(`sb:${o.id}`);for(let o of r.contributes?.diagnostics??[])S.triggerNow(`diag:${o.id}`)};let Ze=()=>{S.triggerNow("builtin:daemon"),_t()},cn=async()=>{if(Me>0||y.getState()!=="ONLINE")return;let o=Be;try{let i=await Fe("core.config.get",{module:"vscode-support",key:"hidden_modules"},{priority:"background",allowConditional:!1});if(Me>0||Be!==o)return;let u=ke(i),f=Je(u,"data")?.value;if(Array.isArray(f)){let h=new Set(f.filter(m=>typeof m=="string"));Se=new Set(h),io(V,h)||(V=h,Te())}}catch{}};y.onStateChange(()=>{let o=y.getState();if((J==="starting"&&o==="ONLINE"||J==="stopping"&&o==="SLEEPING")&&(J=null),o==="CONNECTING"){Ee();return}o==="ONLINE"&&cn(),Ze()}),t.subscriptions.push(d.window.onDidChangeWindowState(o=>{o.focused&&(y.tryConnectFromDisk(!1),Ze())}));let ln=Math.max(500,Math.min(3e4,r.status_poll_ms||2e3)),$e=0,dn=setInterval(()=>{let o=y.getState(),i=d.window.state.focused;if(o==="ONLINE"){i?($e=0,S.triggerNow("builtin:daemon")):($e+=1,$e%2===0&&S.triggerNow("builtin:daemon"));return}if(o==="SLEEPING"){if(i)$e=0;else if($e+=1,$e%3!==0)return;y.tryConnectFromDisk(!1);for(let u of lo){if(!me(u.owner)&&V.has(u.owner))continue;let f=uo(u);f!==u.lastStat&&(u.lastStat=f,S.triggerNow(u.providerId))}}},ln);t.subscriptions.push({dispose:()=>clearInterval(dn)}),Te(),Ye.some(o=>o.includeGitChanges)&&en(),y.tryConnectFromDisk(),Ze()}function Wn(){}0&&(module.exports={activate,deactivate});
