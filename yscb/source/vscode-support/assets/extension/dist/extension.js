"use strict";var yo=Object.create;var st=Object.defineProperty;var vo=Object.getOwnPropertyDescriptor;var wo=Object.getOwnPropertyNames;var xo=Object.getPrototypeOf,ko=Object.prototype.hasOwnProperty;var So=(t,e)=>{for(var r in e)st(t,r,{get:e[r],enumerable:!0})},kr=(t,e,r,s)=>{if(e&&typeof e=="object"||typeof e=="function")for(let n of wo(e))!ko.call(t,n)&&n!==r&&st(t,n,{get:()=>e[n],enumerable:!(s=vo(e,n))||s.enumerable});return t};var Q=(t,e,r)=>(r=t!=null?yo(xo(t)):{},kr(e||!t||!t.__esModule?st(r,"default",{value:t,enumerable:!0}):r,t)),_o=t=>kr(st({},"__esModule",{value:!0}),t);var Qo={};So(Qo,{activate:()=>Ko,deactivate:()=>Xo});module.exports=_o(Qo);var oo=Q(require("node:child_process")),no=Q(require("node:crypto")),ge=Q(require("node:fs")),B=Q(require("node:path")),Zt=require("node:string_decoder"),d=Q(require("vscode"));var Rr=Q(require("node:crypto")),je=Q(require("node:fs")),Mr=Q(require("node:net"));var ct=Q(require("node:child_process")),te=Q(require("node:fs")),lt=Q(require("node:path")),Co=["YSCB_CALLER_MODE","ANTIGRAVITY_AGENT","ANTIGRAVITY_CONVERSATION_ID","ANTIGRAVITY_TRAJECTORY_ID","ANTIGRAVITY_SESSION","AGY_AGENT","AGY_SESSION","CLAUDECODE","CLAUDE_CODE_ENTRYPOINT","CLAUDE_CODE_SESSION_ID","CLAUDE_CODE_SSE_PORT","CODEX_SANDBOX","CODEX_THREAD_ID","CODEX_CI","GEMINI_CLI","CURSOR_AGENT","OPENCODE","AIDER_SESSION","WINDSURF_AGENT"],Eo=["CI","GITHUB_ACTIONS","GITLAB_CI","TF_BUILD","BUILDKITE","CIRCLECI","TRAVIS","JENKINS_URL","BITBUCKET_BUILD_NUMBER"],_r=new Set([...Co,...Eo]);function le(t=process.platform){return t==="win32"?lt.win32:lt.posix}function Ee(t,e=process.platform){let s=le(e).resolve(t);return e==="win32"?s.replace(/[.\s]+$/,"").toLowerCase():s}function ke(t,e,r=process.platform){let s=le(r),n=s.relative(Ee(t,r),Ee(e,r));return n===""||!n.startsWith("..")&&!s.isAbsolute(n)}function Sr(t,e){let r=e.platform??process.platform,s=le(r),n=Ee(t,r),a=s.join(e.realYscbRoot,"config.local");if(ke(a,n,r))return!0;let c=Ee(s.join(e.realHostDir,"yscb.config.local.json"),r);if(n===c)return!0;let l=Ee(s.join(e.realYscbRoot,".cache","daemon","daemon.json"),r);if(n===l)return!0;let p=n.replace(/\\/g,"/").toLowerCase(),m=p.slice(p.lastIndexOf("/")+1);return!!(p.endsWith("/.git/config")||p===".git/config"||m===".env"||m.startsWith(".env.")||m.endsWith(".pem")||m.endsWith(".key")||m.endsWith(".p12"))}function To(t,e,r){let s=le(r),n=[],a=s.resolve(t);for(;;)try{if(te.lstatSync(a).isSymbolicLink()){let m;try{m=te.realpathSync.native(a)}catch{throw new Error("ACCESS_DENIED: dangling symlink rejected.")}if(!e.some(b=>ke(b,m,r)))throw new Error("ACCESS_DENIED: symlink target escapes allowed workspace roots.");a=m}let l=te.realpathSync.native(a);if(!e.some(m=>ke(m,l,r)))throw new Error("ACCESS_DENIED: resolved path escapes allowed workspace roots.");return n.length===0?{realPath:l,exists:!0}:{realPath:s.join(l,...n.reverse()),exists:!1}}catch(c){let l=c?.code;if(l==="ENOENT"){let p=s.dirname(a);if(p===a)throw new Error("ACCESS_DENIED: unable to resolve workspace path root.");n.push(s.basename(a)),a=p;continue}throw c instanceof Error&&c.message.startsWith("ACCESS_DENIED")?c:new Error(`ACCESS_DENIED: failed to stat path (${l??"error"}).`)}}function de(t,e){let r=e.platform??process.platform,s=le(r);if(typeof t!="string")throw new Error("ACCESS_DENIED: URI must be a string.");let n=t.indexOf("://");if(n<=0)throw new Error(`ACCESS_DENIED: malformed SemanticUri '${t}'.`);let a=t.slice(0,n),c=t.slice(n+3);if(c.startsWith("@/")||c==="@")throw new Error(`ACCESS_DENIED: unbound module placeholder in URI '${t}'.`);if(/[\x00-\x1f\x7f]/.test(c)||c.includes("\\")||c.includes(":")||c.startsWith("/"))throw new Error(`ACCESS_DENIED: forbidden character or prefix in URI '${t}'.`);let l=c===""?[]:c.split("/");for(let N of l){if(N===""||N==="."||N==="..")throw new Error(`ACCESS_DENIED: forbidden path segment in URI '${t}'.`);if(r==="win32"&&/[.\s]$/.test(N))throw new Error(`ACCESS_DENIED: trailing dot or space in Windows URI segment '${N}'.`)}let p=Object.prototype.hasOwnProperty.call(e.uriMounts,a)?e.uriMounts[a]:void 0;if(typeof p!="string")throw new Error(`ACCESS_DENIED: URI scheme '${a}://' is not exported in uri_mounts.`);let m=[e.realProjectRoot,e.realHostDir,e.realYscbRoot],b=s.resolve(e.realProjectRoot,p),w=To(b,m,r),y=w.realPath,C=y,I=w.exists;for(let N=0;N<l.length;N+=1){let V=l[N],L=s.join(C,V);if(!I){C=L;continue}try{if(te.lstatSync(L).isSymbolicLink()){let x=te.realpathSync.native(L);if(!ke(y,x,r)||!m.some(U=>ke(U,x,r)))throw new Error(`ACCESS_DENIED: symlink '${V}' escapes mount boundary.`);C=x}else C=r==="linux"?L:te.realpathSync.native(L)}catch(v){let x=v?.code;if(x==="ENOENT"){let U=!1;try{te.lstatSync(L).isSymbolicLink()&&(U=!0)}catch{U=!1}if(U)throw new Error(`ACCESS_DENIED: dangling symlink '${V}' rejected.`);I=!1,C=L;continue}throw v instanceof Error&&v.message.startsWith("ACCESS_DENIED")?v:new Error(`ACCESS_DENIED: path verification failed (${x??"error"}).`)}}let _=l.length>0?s.join(y,...l):y;if(!ke(y,C,r)||!m.some(N=>ke(N,C,r))||Sr(_,e)||Sr(C,e))throw new Error(`ACCESS_DENIED: target '${t}' violates workspace boundary or secret denylist.`);return{realPath:C,exists:I,relPath:c}}function Cr(t,e){let r=t.toUpperCase();return _r.has(r)?!0:e.some(s=>s.length>0&&r.startsWith(s))}function It(t=process.env,e=[]){let r=e.map(n=>n.toUpperCase()).filter(Boolean),s={...t};for(let n of Object.keys(s))Cr(n,r)&&delete s[n];return s}function Er(t=process.env,e={},r=[]){let s=r.map(c=>c.toUpperCase()).filter(Boolean),n={};for(let c of _r)n[c]=null;for(let c of[...Object.keys(t),...Object.keys(e)])Cr(c,s)&&(n[c]=null),c.toUpperCase()==="TERM"&&c!=="TERM"&&(n[c]=null);let a=t.TERM;return n.TERM=!a||a.trim().toLowerCase()==="dumb"?"xterm-256color":a,n}var it=class{cached=null;cacheKey="";invalidate(){this.cached=null,this.cacheKey=""}resolve(e,r,s="",n=process.platform,a=No){let c=`${n}|${e}|${r}|${s}`;if(this.cached&&this.cacheKey===c)return this.cached;let l=le(n),p=[];r&&l.isAbsolute(r)&&p.push({executable:r,launcherFlags:[]});let m=n==="win32"?l.join(e,".venv","Scripts","python.exe"):l.join(e,".venv","bin","python");p.push({executable:m,launcherFlags:[]}),s&&s.trim()&&p.push({executable:s.trim(),launcherFlags:[]}),n==="win32"?(p.push({executable:"python.exe",launcherFlags:[]}),p.push({executable:"py.exe",launcherFlags:["-3"]})):(p.push({executable:"python3",launcherFlags:[]}),p.push({executable:"python",launcherFlags:[]}));for(let b of p)if(a(b.executable,b.launcherFlags))return this.cached=b,this.cacheKey=c,b;throw new Error("No executable Python 3.11+ interpreter found for current OS/container.")}};function No(t,e){try{return ct.execFileSync(t,[...e,"-c","import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"],{shell:!1,windowsHide:!0,timeout:1500,stdio:"ignore"}),!0}catch{return!1}}function dt(t,e={},r){let s;if(Array.isArray(r?.cli_command_path)&&r.cli_command_path.length>0)s=r.cli_command_path.map(a=>String(a));else{let a=t.split(".").filter(Boolean);s=a[0]==="core"&&a.length>1?a.slice(1):a}let n=new Set;if(Array.isArray(r?.cli_positional_fields)){for(let a of r.cli_positional_fields)if(Object.prototype.hasOwnProperty.call(e,a)){let c=e[a];if(Array.isArray(c)){for(let l of c)l!=null&&s.push(typeof l=="string"?l:JSON.stringify(l));n.add(a)}else c!=null&&(s.push(typeof c=="string"?c:JSON.stringify(c)),n.add(a))}}for(let[a,c]of Object.entries(e)){if(n.has(a))continue;let l=`--${a.replace(/_/g,"-")}`;typeof c=="boolean"?c&&s.push(l):c!=null&&s.push(l,typeof c=="string"?c:JSON.stringify(c))}return s}function Do(t,e=!1){if(e)throw new Error("SECURITY_BLOCKED: secret values are strictly forbidden in CLI argv.");for(let r of t)if(typeof r!="string"||r.includes("\0"))throw new Error("SECURITY_BLOCKED: CLI argument contains forbidden NUL byte.")}async function Tr(t){Do(t.argv,t.isSecret===!0);let e=[...t.launcherFlags,t.realYscbEntryPath,...t.argv];return new Promise((r,s)=>{ct.execFile(t.pythonExe,e,{cwd:t.realHostDir,shell:!1,windowsHide:!0,env:It(process.env,t.agentEnvPrefixes),timeout:t.timeoutMs??15e3,maxBuffer:4*1024*1024},(n,a,c)=>{if(n){let l=new Error(`Headless yscb invocation failed (code=${String(n.code??"err")}).`);s(l);return}r({stdout:String(a),stderr:String(c)})})})}var Po=/^[a-z][a-z0-9_-]{0,63}$/,at=class{constructor(e,r=process.platform){this.platform=r;this.modulesRoot=le(r).join(e,".modules")}modulesRoot;cache=new Map;invalidate(){this.cache.clear()}lookup(e){let r=e.indexOf(".");if(r<=0)return;let s=e.slice(0,r);return Po.test(s)?this.loadModuleTasks(s)?.get(e):void 0}loadModuleTasks(e){let s=le(this.platform).join(this.modulesRoot,e,"tasks.index.json");try{let n=te.lstatSync(s);if(!n.isFile()||n.isSymbolicLink())return null;let a=te.realpathSync.native(this.modulesRoot),c=te.realpathSync.native(s);if(!ke(a,c,this.platform))return null;let l=this.cache.get(e);if(l&&l.mtimeMs===n.mtimeMs&&l.size===n.size)return l.tasks;let p=JSON.parse(te.readFileSync(c,"utf8")),m=Array.isArray(p?.tasks)?p.tasks:[],b=new Map;for(let w of m){if(!w||typeof w!="object"||Array.isArray(w))continue;let y=w,C=typeof y.task_id=="string"?y.task_id:"";if(!C)continue;let I={};if(Array.isArray(y.command_path)&&y.command_path.length>0&&y.command_path.every(_=>typeof _=="string"&&_.length>0)&&(I.cli_command_path=e==="core"?[...y.command_path]:[e,...y.command_path]),Array.isArray(y.args)){let _=[];for(let N of y.args)if(N&&typeof N=="object"&&!Array.isArray(N)){let V=N.field;typeof V=="string"&&V.length>0&&_.push(V)}_.length>0&&(I.cli_positional_fields=_)}b.set(C,I)}return this.cache.set(e,{mtimeMs:n.mtimeMs,size:n.size,tasks:b}),b}catch{return null}}};function Nr(t,e,r=process.platform){let s=t.replace(/\\/g,"/"),n=/(?:^|\/)\.cache\/(.+)$/.exec(s);if(!n)return null;let a=n[1].split("/");if(a.length===0)return null;for(let m of a)if(!m||m==="."||m===".."||m.includes(":")||/[\x00-\x1f\x7f]/.test(m))return null;let c=le(r),l=c.join(e,".cache"),p=0;for(;p<a.length-1&&!/[*?[\]{}]/.test(a[p]);)p+=1;if(p>0){let m=c.join(l,...a.slice(0,p));if(!ke(l,m,r))return null;try{let b=te.lstatSync(m);if(b.isDirectory()&&!b.isSymbolicLink())return{baseDir:m,pattern:a.slice(p).join("/")}}catch{}}return{baseDir:l,pattern:a.join("/")}}var Dr=2,$t=64*1024*1024,Ao=2e3,Pr=[250,600,1200];function Lt(t){let e={kind:t.kind,stream_id:t.stream_id,payload:t.payload};t.meta&&Object.keys(t.meta).length>0&&(e.meta=t.meta);let r=Buffer.from(JSON.stringify(e),"utf8");if(r.length>$t)throw new Error(`RPC frame exceeds ${$t} bytes.`);let s=Buffer.allocUnsafe(4);return s.writeUInt32BE(r.length,0),Buffer.concat([s,r])}function Ro(t,e,r=process.platform){let s=le(r);if(typeof t!="string"||!s.isAbsolute(t))return!1;try{let n=je.realpathSync.native(t);return Ee(n,r)===Ee(e,r)}catch{return!1}}function Ar(t,e,r=process.platform){try{let s=je.readFileSync(t,"utf8"),n=JSON.parse(s);return typeof n.pid!="number"||typeof n.host!="string"||typeof n.port!="number"||!Number.isInteger(n.port)||n.port<1||n.port>65535||typeof n.boot_id!="string"||typeof n.auth_token!="string"||typeof n.workspace_root!="string"||!Ro(n.workspace_root,e,r)?null:n}catch{return null}}var ut=class{constructor(e,r,s,n=()=>{},a=process.platform){this.endpointPath=e;this.realYscbRoot=r;this.realHostDir=s;this.logFn=n;this.platform=a}state="SLEEPING";connectionEpoch=0;socket=null;currentBootId=null;currentPort=null;staleBootId=null;staleEndpointMtimeMs=null;bootRetryBootId=null;bootRetryCount=0;retryTimer=null;nextStreamId=1;recvBuffer=Buffer.alloc(0);pendingControls=new Map;pendingCalls=new Map;onlineWaiters=[];stateListeners=[];getState(){return this.state}getEpoch(){return this.connectionEpoch}onStateChange(e){return this.stateListeners.push(e),()=>{this.stateListeners=this.stateListeners.filter(r=>r!==e)}}setState(e){if(this.state!==e){if(this.state=e,e==="ONLINE"){let r=this.onlineWaiters.splice(0);for(let s of r)clearTimeout(s.timer),s.resolve()}for(let r of this.stateListeners)try{r(e)}catch{}}}rejectAllPending(e){for(let[r,s]of this.pendingControls.entries())clearTimeout(s.timer),this.pendingControls.delete(r),s.reject(new Error(e));for(let[r,s]of this.pendingCalls.entries())clearTimeout(s.timer),this.pendingCalls.delete(r),s.reject(new Error(`${e} (task=${s.taskId}, stream=${r})`));if(this.state==="STOPPING"){let r=this.onlineWaiters.splice(0);for(let s of r)clearTimeout(s.timer),s.reject(new Error(e))}}allocateStreamId(){let e=0;for(;this.pendingCalls.has(this.nextStreamId)||this.nextStreamId>2147483645;)if(this.nextStreamId=this.nextStreamId>=2147483645?1:this.nextStreamId+2,e+=1,e>1e5)throw new Error("RPC stream_id space exhausted.");let r=this.nextStreamId;return this.nextStreamId=r>=2147483645?1:r+2,r}clearRetryTimer(){this.retryTimer!==null&&(clearTimeout(this.retryTimer),this.retryTimer=null)}readEndpointMtimeMs(){try{return je.statSync(this.endpointPath).mtimeMs}catch{return null}}tryConnectFromDisk(e=!1){if(this.state==="STOPPING")return;e&&(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0);let r=Ar(this.endpointPath,this.realYscbRoot,this.platform);if(!r){if(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.state==="SLEEPING")return;this.disconnectToSleeping("DAEMON_GONE");return}if(!e&&this.staleBootId!==null&&r.boot_id===this.staleBootId){let s=this.readEndpointMtimeMs();if(s===null||s===this.staleEndpointMtimeMs)return;this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0}(this.state==="ONLINE"||this.state==="CONNECTING")&&this.currentBootId===r.boot_id||(this.bootRetryBootId!==r.boot_id&&(this.bootRetryBootId=r.boot_id,this.bootRetryCount=0),this.connectEndpoint(r))}connectEndpoint(e){let r=this.currentBootId;this.connectionEpoch+=1;let s=this.connectionEpoch;if(this.socket){let l=this.socket;this.socket=null,l.removeAllListeners(),l.destroy()}this.recvBuffer=Buffer.alloc(0),r!==null&&r!==e.boot_id?this.rejectAllPending("DAEMON_RESTARTED"):this.rejectAllPending("RPC_RECONNECTING"),this.currentBootId=e.boot_id,this.currentPort=e.port,this.staleBootId=null,this.setState("CONNECTING");let n=Mr.createConnection({host:e.host,port:e.port});n.setNoDelay(!0),this.socket=n;let a=setTimeout(()=>{s!==this.connectionEpoch||this.state!=="CONNECTING"||(this.logFn(`RPC handshake timeout (boot=${e.boot_id.slice(0,8)}).`),this.staleBootId=e.boot_id,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.disconnectToSleeping("HANDSHAKE_TIMEOUT"))},Ao),c=l=>{if(clearTimeout(a),s!==this.connectionEpoch)return;let p=this.currentBootId,m=this.currentPort;this.socket===n&&(this.socket=null),n.removeAllListeners(),n.destroy(),this.recvBuffer=Buffer.alloc(0),this.rejectAllPending(l);let b=this.state==="CONNECTING",w=Ar(this.endpointPath,this.realYscbRoot,this.platform);if(!w){this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.currentBootId=null,this.currentPort=null,this.setState("SLEEPING");return}if(w.boot_id===p&&w.port===m){if(this.currentBootId=null,this.currentPort=null,b&&l==="RPC_TRANSPORT_ERROR"&&p!==null&&this.bootRetryCount<Pr.length){let y=Pr[this.bootRetryCount];this.bootRetryBootId=p,this.bootRetryCount+=1,this.setState("SLEEPING"),this.clearRetryTimer(),this.retryTimer=setTimeout(()=>{this.retryTimer=null,this.state==="SLEEPING"&&this.tryConnectFromDisk(!1)},y);return}this.staleBootId=p,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.setState("SLEEPING");return}this.bootRetryBootId=w.boot_id,this.bootRetryCount=0,this.connectEndpoint(w)};n.on("connect",()=>{if(s!==this.connectionEpoch)return;let l=Lt({kind:"hello",stream_id:0,payload:{protocol:Dr,auth_token:e.auth_token,boot_id:e.boot_id,workspace_root:this.realYscbRoot}});n.write(l)}),n.on("data",l=>{s===this.connectionEpoch&&(this.recvBuffer=this.recvBuffer.length===0?l:Buffer.concat([this.recvBuffer,l]),this.drainFrames(s,e.boot_id,a))}),n.on("error",()=>c("RPC_TRANSPORT_ERROR")),n.on("close",()=>c("RPC_TRANSPORT_CLOSED"))}drainFrames(e,r,s){for(;this.recvBuffer.length>=4;){let n=this.recvBuffer.readUInt32BE(0);if(n>$t){this.disconnectToSleeping("FRAME_TOO_LARGE");return}if(this.recvBuffer.length<4+n)return;let a=this.recvBuffer.subarray(4,4+n).toString("utf8");this.recvBuffer=this.recvBuffer.length===4+n?Buffer.alloc(0):this.recvBuffer.subarray(4+n);let c;try{c=JSON.parse(a)}catch{this.disconnectToSleeping("FRAME_JSON_INVALID");return}if(e!==this.connectionEpoch)return;this.handleInboundFrame(c,r,s)}}handleInboundFrame(e,r,s){if(e.kind==="hello_ack"&&e.stream_id===0){clearTimeout(s),e.payload?.ok===!0&&e.payload?.protocol===Dr&&e.payload?.boot_id===r?(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.setState("ONLINE")):(this.staleBootId=r,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.disconnectToSleeping("HELLO_REJECTED"));return}if(e.kind==="control_ack"&&e.stream_id===0){let n=typeof e.meta?.req_id=="string"?e.meta.req_id:"",a=this.pendingControls.get(n);a&&(clearTimeout(a.timer),this.pendingControls.delete(n),a.resolve(e.payload??{}));return}if(e.kind==="call_result"&&e.stream_id>0){let n=this.pendingCalls.get(e.stream_id);if(n){clearTimeout(n.timer),this.pendingCalls.delete(e.stream_id);let a=e.payload&&typeof e.payload=="object"?e.payload:{},c=typeof e.meta?.error_code=="string"?e.meta.error_code:"",l=typeof e.meta?.error_message=="string"?e.meta.error_message:"";a.ok!==!0&&!a.error&&(c||l)?n.resolve({...a,ok:!1,error:{code:c||"RPC_ERROR",message:l||"Daemon task rejected."}}):n.resolve(a)}}}disconnectToSleeping(e){if(this.clearRetryTimer(),this.connectionEpoch+=1,this.socket){let r=this.socket;this.socket=null,r.removeAllListeners(),r.destroy()}this.recvBuffer=Buffer.alloc(0),this.currentBootId=null,this.currentPort=null,this.rejectAllPending(e),this.state!=="STOPPING"&&this.setState("SLEEPING")}waitForOnline(e=1e4){return this.state==="ONLINE"?Promise.resolve():this.state==="STOPPING"?Promise.reject(new Error("EXTENSION_DISPOSED")):new Promise((r,s)=>{let n={resolve:r,reject:s,timer:setTimeout(()=>{this.onlineWaiters=this.onlineWaiters.filter(a=>a!==n),s(new Error(`Timed out waiting ${e}ms for daemon HELLO_ACK.`))},e)};this.onlineWaiters.push(n),this.tryConnectFromDisk(!0)})}sendControl(e,r,s=5e3){if(this.state!=="ONLINE"||!this.socket)return Promise.reject(new Error("RPC_NOT_ONLINE"));let n=Rr.randomBytes(12).toString("hex"),a=Lt({kind:e,stream_id:0,payload:r,meta:{req_id:n}});return new Promise((c,l)=>{let p=setTimeout(()=>{this.pendingControls.delete(n),l(new Error(`Control frame '${e}' timed out after ${s}ms.`))},s);this.pendingControls.set(n,{resolve:c,reject:l,timer:p}),this.socket.write(a)})}async queryStatus(e=3e3){let r=await this.sendControl("control_status",{},e);return r.ok===!0&&r.status&&typeof r.status=="object"?r.status:null}callTask(e,r,s={}){if(this.state!=="ONLINE"||!this.socket)return Promise.reject(new Error(`RPC_NOT_ONLINE (task=${e})`));let n=s.priority??"background",a=s.allowConditional??!1,c=s.timeoutMs??15e3,l=this.allocateStreamId(),p={task_id:e,raw_input:r,workspace_root:this.realYscbRoot,caller_cwd:this.realHostDir,caller_env:{},caller_surface:"sdk",priority:n,approval_scope:[],allow_conditional:a,timeout_ms:c,propagation:{},client_owns_flight_logs:!1,include_presentation:!1},m=Lt({kind:"call_start",stream_id:l,payload:p});return new Promise((b,w)=>{let y=setTimeout(()=>{this.pendingCalls.delete(l),this.logFn(`RPC timeout (task=${e}, stream=${l}, code=TASK_TIMEOUT).`),w(new Error(`RPC timeout (task=${e}, stream=${l}, code=TASK_TIMEOUT).`))},c);this.pendingCalls.set(l,{taskId:e,resolve:b,reject:w,timer:y}),this.socket.write(m)})}dispose(){this.setState("STOPPING"),this.disconnectToSleeping("EXTENSION_DISPOSED")}};function Se(t){if(t.ok!==!0){let e=t.error,r=typeof e?.code=="string"?e.code:"RPC_ERROR",s=typeof e?.message=="string"?e.message:"Daemon task failed.";throw new Error(`[${r}] ${s}`)}return t.raw_value}var fe=Q(require("node:fs")),Bt=Q(require("node:path")),jt=2*1024*1024,Mo=3e4;function Or(t){if(t.includes("\0"))return{argv:[],error:"Command contains forbidden NUL byte."};let e=[],r="",s=!1,n=null,a=!1;for(let c=0;c<t.length;c+=1){let l=t[c];if(a){r+=l,s=!0,a=!1;continue}if(n==="'"){l==="'"?n=null:r+=l;continue}if(n==='"'){l==='"'?n=null:l==="\\"&&c+1<t.length&&(t[c+1]==='"'||t[c+1]==="\\")?a=!0:r+=l;continue}if(l==="'"||l==='"'){n=l,s=!0;continue}if(l==="\\"&&c+1<t.length&&(t[c+1]===" "||t[c+1]==="'"||t[c+1]==='"')){a=!0,s=!0;continue}if(/\s/.test(l)){s&&(e.push(r),r="",s=!1);continue}r+=l,s=!0}return a&&(r+="\\",s=!0),n!==null?{argv:[],error:`Unclosed ${n} quote in command.`}:(s&&e.push(r),e.length>0&&e[0].toLowerCase()==="yscb"&&e.shift(),{argv:e})}function Oo(t){let e=t.trim();if(!e)return null;try{let r=JSON.parse(e);if(!r||typeof r!="object"||Array.isArray(r))return null;let s=typeof r.task_id=="string"?r.task_id:"";if(!s)return null;let n=Array.isArray(r.args)?r.args.filter(a=>typeof a=="string"):[];return{ts_utc:typeof r.ts_utc=="string"?r.ts_utc:"",epoch_ms:typeof r.epoch_ms=="number"&&Number.isFinite(r.epoch_ms)?r.epoch_ms:0,trace_id:typeof r.trace_id=="string"?r.trace_id:"",pid:typeof r.pid=="number"&&Number.isFinite(r.pid)?r.pid:-1,task_id:s,args:n,caller_mode:typeof r.caller_mode=="string"?r.caller_mode.toLowerCase():"unknown",executed_hot:r.executed_hot===!0,exit_code:typeof r.exit_code=="number"&&Number.isFinite(r.exit_code)?r.exit_code:0,ok:r.ok!==!1,error_code:typeof r.error_code=="string"?r.error_code:"",duration_ms:typeof r.duration_ms=="number"&&Number.isFinite(r.duration_ms)?r.duration_ms:0}}catch{return null}}function Io(t){return t===""?'""':/[\s"']/.test(t)?`"${t.replace(/\\/g,"\\\\").replace(/"/g,'\\"')}"`:t}function Lo(t){let e=/T(\d{2}:\d{2}:\d{2})/.exec(t);return e?e[1]:new Date().toISOString().slice(11,19)}function Ft(t){let e=Lo(t.ts_utc),r=t.caller_mode.toUpperCase(),n=`[${r==="SDK"?" SDK ":r.padEnd(5)}]`,a;t.caller_mode==="agent"?a=`\x1B[36m${n}\x1B[0m`:t.caller_mode==="human"?a=`\x1B[32m${n}\x1B[0m`:t.caller_mode==="event"?a=`\x1B[35m${n}\x1B[0m`:a=`\x1B[33m${n}\x1B[0m`;let c=t.executed_hot?"\x1B[90m[HOT]\x1B[0m ":"\x1B[90m[COLD]\x1B[0m",l=t.ok?"\x1B[32m✓\x1B[0m":"\x1B[31m✗\x1B[0m",p=t.args.length>0?t.args.map(Io).join(" "):t.task_id,m=`\x1B[90m(${Math.round(t.duration_ms)}ms)\x1B[0m`,b=t.ok?"":` \x1B[31m[${t.error_code||`exit=${t.exit_code}`}]\x1B[0m`;return`\x1B[90m${e}\x1B[0m ${a} ${c} ${l} ${p} ${m}${b}\r
`}var pt=class{active=new Set;recent=new Map;trackStart(e){typeof e=="number"&&e>0&&this.active.add(e)}trackExit(e,r=Date.now()){typeof e=="number"&&e>0&&(this.active.delete(e),this.recent.set(e,r+Mo))}isSelfPid(e,r=Date.now()){if(e<=0)return!1;if(this.active.has(e))return!0;let s=this.recent.get(e);return s===void 0?!1:s>=r?!0:(this.recent.delete(e),!1)}prune(e=Date.now()){for(let[r,s]of this.recent.entries())s<e&&this.recent.delete(r)}},ft=class{perfDir;offsets=new Map;remainders=new Map;constructor(e){this.perfDir=Bt.join(e,".cache","logs","perf")}listRegularJsonlFiles(){let e;try{e=fe.readdirSync(this.perfDir).filter(s=>s.endsWith(".jsonl")).sort()}catch{return[]}let r=[];for(let s of e){let n=Bt.join(this.perfDir,s);try{let a=fe.lstatSync(n);if(a.isSymbolicLink()||!a.isFile())continue;r.push({name:s,fullPath:n,size:a.size})}catch{continue}}return r}seedToCurrentEof(){this.offsets.clear(),this.remainders.clear();for(let e of this.listRegularJsonlFiles())this.offsets.set(e.name,e.size)}pollNewRecords(){let e=this.listRegularJsonlFiles(),r=new Set,s=[];for(let n of e){r.add(n.name);let a=this.offsets.get(n.name);if((a===void 0||n.size<a)&&(a=0,this.remainders.delete(n.name)),n.size<=a){this.offsets.set(n.name,n.size);continue}let c=a,l=n.size-c;l>jt&&(c=n.size-jt,l=jt,this.remainders.delete(n.name));let p,m=null;try{m=fe.openSync(n.fullPath,"r"),p=Buffer.allocUnsafe(l);let I=fe.readSync(m,p,0,l,c);p=p.subarray(0,I),this.offsets.set(n.name,c+I)}catch{continue}finally{if(m!==null)try{fe.closeSync(m)}catch{}}let b=this.remainders.get(n.name),w=b&&b.length>0?Buffer.concat([b,p]):p,y=0,C=w.indexOf(10,y);for(;C!==-1;){let I=w.subarray(y,C).toString("utf8"),_=Oo(I);_&&s.push(_),y=C+1,C=w.indexOf(10,y)}y<w.length?this.remainders.set(n.name,Buffer.from(w.subarray(y))):this.remainders.delete(n.name)}for(let n of Array.from(this.offsets.keys()))r.has(n)||(this.offsets.delete(n),this.remainders.delete(n));return s}};var W=Q(require("node:fs")),Ae=Q(require("node:path"));function $o(t,e=0,r=65536){let s=null;try{s=W.openSync(t,"r");let n=W.fstatSync(s),a=e;n.size<a&&(a=0);let c=n.size-a;if(c<=0)return{entries:[],nextOffset:a};let l=a,p=c;c>r&&(l=n.size-r,p=r);let m=Buffer.allocUnsafe(p),b=W.readSync(s,m,0,p,l),w=m.subarray(0,b),y=l+b,C=w;if(l>0){let N=w.indexOf(10);if(N===-1)return{entries:[],nextOffset:y};C=w.subarray(N+1)}let I=C.toString("utf8"),_=[];for(let N of I.split(/\r?\n/)){let V=N.trim();if(V)try{let L=JSON.parse(V);L&&typeof L=="object"&&!Array.isArray(L)&&_.push(L)}catch{}}return{entries:_,nextOffset:y}}catch{return{entries:[],nextOffset:e}}finally{if(s!==null)try{W.closeSync(s)}catch{}}}function Re(t){let e=null;try{e=W.openSync(t,"r");let r=W.readFileSync(e,"utf8");return JSON.parse(r)}catch{return null}finally{if(e!==null)try{W.closeSync(e)}catch{}}}function Vt(t,e,r){try{let s=de(t,e);return s.exists?Re(s.realPath):null}catch(s){return r?.(s),null}}function ht(t,e){try{let r=de(t,e);if(!r.exists)return null;let s=W.lstatSync(r.realPath);return!s.isFile()||s.isSymbolicLink()?null:`${s.mtimeMs}:${s.size}`}catch{return null}}function Lr(t,e,r){if(!/^[a-z][a-z0-9_-]{0,63}$/.test(r))throw new Error(`Invalid module ID: '${r}'`);let s=Ae.join(t,".vscode","schemas","config",`${r}.schema.json`),n=Ae.join(e,"config",r,"config.project.json"),a=Re(s),c=Re(n)??{};return{schema:a,projectLayer:c}}function Ir(t){return(typeof t.task_id=="string"?t.task_id:"")!=="core.daemon.start"?!1:(Array.isArray(t.args)?t.args:[]).some(s=>s==="--supervisor"||s==="--console")?!0:typeof t.duration_ms=="number"&&t.duration_ms>6e4}function $r(t,e){let r=new Map,s=new Map,n=t?.by_task;if(n&&typeof n=="object"&&!Array.isArray(n))for(let[p,m]of Object.entries(n)){if(!m||typeof m!="object"||Array.isArray(m))continue;let b=m,w=typeof b.avg_ms=="number"?b.avg_ms:typeof b.max_ms=="number"?b.max_ms:0,y=typeof b.count=="number"?b.count:void 0,C=`online:${p}`;r.set(C,{turn_id:C,task_id:p,duration_ms:w,source:"online",count:y}),s.set(p,C)}let a=t?.recent_turns??t?.turns;if(Array.isArray(a))for(let p of a){if(!p||typeof p!="object"||Array.isArray(p))continue;let m=p;if(Ir(m))continue;let b=typeof m.trace_id=="string"?m.trace_id:typeof m.turn_id=="string"?m.turn_id:"",w=typeof m.task_id=="string"?m.task_id:"unknown",y=typeof m.duration_ms=="number"?m.duration_ms:0;b&&r.set(b,{turn_id:b,task_id:w,duration_ms:y,source:"online"})}let c=new Set,l=new Map;for(let p=e.length-1;p>=0;p-=1){let m=e[p];if(Ir(m))continue;let b=typeof m.trace_id=="string"?m.trace_id:typeof m.turn_id=="string"?m.turn_id:"";if(!b||r.has(b)||c.has(b))continue;c.add(b);let w=typeof m.task_id=="string"?m.task_id:"unknown",y=typeof m.duration_ms=="number"?m.duration_ms:0,C=typeof m._source_uri=="string"?m._source_uri:void 0,I=s.get(w);if(I){let N=r.get(I);N&&!N.source_uri&&C&&r.set(I,{...N,source_uri:C});continue}let _=l.get(w);_?(_.sumMs+=y,_.count+=1):l.set(w,{firstTurnId:b,sumMs:y,count:1,latestSourceUri:C})}for(let[p,m]of l.entries())r.set(m.firstTurnId,{turn_id:m.firstTurnId,task_id:p,duration_ms:m.sumMs/m.count,source:"disk",count:m.count,source_uri:m.latestSourceUri});return Array.from(r.values())}function Ht(t,e){let r=Ae.join(t,".cache","logs",e);try{let s=W.readdirSync(r).filter(c=>c.endsWith(".jsonl")),n=null,a=-1;for(let c of s)try{let l=W.lstatSync(Ae.join(r,c));if(!l.isFile()||l.isSymbolicLink())continue;(l.mtimeMs>a||l.mtimeMs===a&&(n===null||c>n))&&(a=l.mtimeMs,n=c)}catch{}return n?`cache://logs/${e}/${n}`:null}catch{return null}}var mt=class{perfDir;fileCache=new Map;constructor(e){this.perfDir=Ae.join(e,".cache","logs","perf")}scan(){let e;try{e=W.readdirSync(this.perfDir).filter(p=>p.endsWith(".jsonl")).sort()}catch{return this.fileCache.clear(),{latestPerfLogUri:null,entries:[]}}let r=null,s=-1,n=[];for(let p of e){let m=Ae.join(this.perfDir,p);try{let b=W.lstatSync(m);if(!b.isFile()||b.isSymbolicLink())continue;n.push({name:p,fullPath:m,mtimeMs:b.mtimeMs,size:b.size}),(b.mtimeMs>s||b.mtimeMs===s&&(r===null||p>r))&&(s=b.mtimeMs,r=p)}catch{continue}}let a=n.slice(-3),c=new Set(a.map(p=>p.name));for(let p of Array.from(this.fileCache.keys()))c.has(p)||this.fileCache.delete(p);let l=[];for(let p of a){let m=this.fileCache.get(p.name);if(m&&m.mtimeMs===p.mtimeMs&&m.size===p.size){for(let C of m.entries)l.push(C);continue}let b=$o(p.fullPath,0,65536),w=`cache://logs/perf/${p.name}`,y=b.entries.map(C=>({...C,_source_uri:w}));this.fileCache.set(p.name,{mtimeMs:p.mtimeMs,size:p.size,entries:y});for(let C of y)l.push(C)}return{latestPerfLogUri:r?`cache://logs/perf/${r}`:null,entries:l}}};function qe(t,e){if(!t||typeof t!="object"||Array.isArray(t))return null;let r=t[e];return r&&typeof r=="object"&&!Array.isArray(r)?r:null}var jo=4,Bo=350,Fo=12,jr=1e3,Br=/^[a-z][a-z0-9_-]{0,63}$/,Vo=new Set(["core","vscode-support"]),Ho=new Set([".git","node_modules",".venv","__pycache__"]);function Vr(t,e,r=!1){let s=t.replace(/\\/g,"/").replace(/^\/+/,""),n=s.split("/");for(let a of n)if(Ho.has(a))return!0;if(!r){let a=e.replace(/\\/g,"/").replace(/^\.\//,"").replace(/\/+$/,""),c=a&&a!=="."?`${a}/.cache/`:".cache/";if(s.startsWith(c)||s.includes("/.cache/"))return!0}return!1}var gt=class{constructor(e=Bo,r=jo){this.debounceMs=e;this.maxConcurrent=r}timers=new Map;inFlight=new Set;dirty=new Set;visible=new Map;stale=new Set;suspended=new Set;runners=new Map;waitQueue=[];activeCount=0;disposed=!1;register(e,r,s=!0){this.runners.set(e,r),this.visible.set(e,s)}setVisible(e,r){return this.visible.set(e,r),r&&this.stale.has(e)&&!this.suspended.has(e)?(this.stale.delete(e),this.triggerNow(e),!0):!1}setSuspended(e,r){if(r){this.suspended.add(e);let n=this.timers.get(e);n&&(clearTimeout(n),this.timers.delete(e)),this.dirty.delete(e),this.stale.delete(e);return}this.suspended.delete(e)&&(this.visible.get(e)===!1?this.stale.add(e):this.triggerNow(e))}scheduleDebounced(e){if(this.disposed||this.suspended.has(e))return;if(this.visible.get(e)===!1){this.stale.add(e);return}let r=this.timers.get(e);r&&clearTimeout(r);let s=setTimeout(()=>{this.timers.delete(e),this.triggerNow(e)},this.debounceMs);this.timers.set(e,s)}triggerNow(e){if(!(this.disposed||this.suspended.has(e))){if(this.visible.get(e)===!1){this.stale.add(e);return}if(this.inFlight.has(e)){this.dirty.add(e);return}this.executeSingleFlight(e)}}acquireSlot(){return this.activeCount<this.maxConcurrent?(this.activeCount+=1,Promise.resolve()):new Promise(e=>{this.waitQueue.push(()=>{this.activeCount+=1,e()})})}releaseSlot(){this.activeCount=Math.max(0,this.activeCount-1);let e=this.waitQueue.shift();e&&e()}async executeSingleFlight(e){let r=this.runners.get(e);if(r){this.inFlight.add(e);try{await this.acquireSlot();try{this.disposed||await r()}catch{}finally{this.releaseSlot()}}finally{this.inFlight.delete(e),!this.disposed&&!this.suspended.has(e)&&this.dirty.has(e)&&(this.dirty.delete(e),this.visible.get(e)!==!1?this.executeSingleFlight(e):this.stale.add(e))}}}dispose(){this.disposed=!0;for(let e of this.timers.values())clearTimeout(e);this.timers.clear(),this.dirty.clear(),this.stale.clear()}};function Hr(t){let e=0;function r(s,n){if(n>Fo||e>=jr)return[];let a=[];for(let c of s){if(e>=jr)break;e+=1;let l=Array.isArray(c.children)?r(c.children,n+1):[];a.push({...c,children:l})}return a}return r(Array.isArray(t.nodes)?t.nodes:[],1)}function me(t){if(!t||typeof t!="object")return null;let e=typeof t.resource_uri=="string"&&t.resource_uri.trim()?t.resource_uri.trim():null,r=t.command?.kind==="open_file"&&typeof t.command.target_uri=="string"&&t.command.target_uri.trim()?t.command.target_uri.trim():null,s=e??r;if(!s)return null;let n=t.resource_kind==="dir"?"dir":"file",a=n==="file"&&s.toLowerCase().endsWith(".md");return{uri:s,kind:n,isMarkdown:a}}function Jr(t,e){let r=[],s=me(t);if(s&&(r.push("res:any",s.kind==="dir"?"res:dir":"res:file"),s.isMarkdown&&r.push("res:md")),Array.isArray(t.action_ids)&&t.action_ids.length>0)for(let n of t.action_ids)e.has(n)&&r.push(`act:${n}`);return r.length>0?`yscbNode ${r.join(" ")}`:void 0}function Wr(t,e,r,s){let n=me(r),a=Array.isArray(r.action_ids)?r.action_ids.filter(l=>s.has(l)):[];if(!n&&a.length===0)return null;let c={webviewSection:"yscbNode",preventDefaultContextMenuItems:!0,yscbViewId:t,yscbNodeId:e};n&&(c.yscbResAny=!0,n.kind==="dir"?c.yscbResDir=!0:(c.yscbResFile=!0,n.isMarkdown&&(c.yscbResMd=!0)));for(let l of a)c[`yscbAct_${l}`]=!0;return c}var bt=class{lastBootId=null;lastTasksHandled=null;selfBudget=0;inFlightSelf=0;preAbsorbedInFlight=0;recordSelfDispatch(){this.selfBudget+=1}cancelSelfDispatch(){this.selfBudget>0&&(this.selfBudget-=1)}beginSelfCall(){this.inFlightSelf+=1}finishSelfCall(e){if(this.inFlightSelf>0&&(this.inFlightSelf-=1),this.preAbsorbedInFlight>0){this.preAbsorbedInFlight-=1;return}e&&this.lastBootId!==null&&(this.selfBudget+=1)}reset(){this.lastBootId=null,this.lastTasksHandled=null,this.selfBudget=0,this.inFlightSelf=0,this.preAbsorbedInFlight=0}observeSnapshot(e,r){if(this.lastBootId===null||this.lastTasksHandled===null)return this.lastBootId=e,this.lastTasksHandled=r,this.selfBudget=0,this.preAbsorbedInFlight=0,!1;if(e!==this.lastBootId)return this.lastBootId=e,this.lastTasksHandled=r,this.selfBudget=0,this.preAbsorbedInFlight=0,!0;let s=Math.max(0,r-this.lastTasksHandled);if(this.lastTasksHandled=r,s===0)return!1;let n=Math.min(s,this.selfBudget);this.selfBudget-=n;let a=s-n;if(a>0){let c=Math.max(0,this.inFlightSelf-this.preAbsorbedInFlight),l=Math.min(a,c);this.preAbsorbedInFlight+=l,a-=l}return a>0}};function Jo(t,e){let r=t.replace(/\\/g,"/").replace(/^\/+/,"");for(let s of e){let n=s.replace(/\\/g,"/").replace(/^\/+/,"").replace(/\/+$/,"");if(!(!n||n===".")&&(r===n||r.startsWith(`${n}/`)))return!0}return!1}function Gr(t,e){let r=t.filter(n=>n.relPosixPath&&!Jo(n.relPosixPath,e)).sort((n,a)=>n.relPosixPath.localeCompare(a.relPosixPath));if(r.length===0)return null;let s=r.slice(0,100).map(n=>{let a=n.relPosixPath.lastIndexOf("/"),c=a>=0?n.relPosixPath.slice(a+1):n.relPosixPath,l=a>=0?n.relPosixPath.slice(0,a):"",p=`project://${n.relPosixPath}`;return{id:`yscb:git:file:${n.relPosixPath}`,label:`${n.badge}  ${c}`,description:l,tooltip:`[${n.badge}] ${n.relPosixPath} (Click for Git Diff)`,icon:"diff",icon_color:n.badgeColor,command:{kind:"open_git_diff",target_uri:p},resource_uri:p,resource_kind:"file"}});return r.length>100&&s.push({id:"yscb:git:overflow",label:`… and ${r.length-100} more changed file(s)`,icon:"ellipsis",icon_color:"muted"}),{id:"yscb:git:changed",label:`Changed Files (${r.length})`,icon:"git-branch",icon_color:"blue",expanded:!1,children:s}}function Ur(t,e){if(!e)return[...t];let r=[...t],s=r.findIndex(n=>Array.isArray(n.children)&&n.children.length>0);return s>=0?r.splice(s,0,e):r.push(e),r}function he(t){return Vo.has(t)}function zr(t,e,r){if(!Br.test(e))throw new Error(`Invalid module ID: '${e}'`);let s=new Set;for(let n of t)typeof n=="string"&&Br.test(n)&&s.add(n);return r?s.add(e):s.delete(e),Array.from(s).sort()}function Jt(t){let e=Number.isFinite(t)&&t>=0?Math.floor(t):0;if(e<60)return`${e}s`;let r=Math.floor(e/60),s=e%60;if(r<60)return s>0?`${r}m ${s}s`:`${r}m`;let n=Math.floor(r/60),a=r%60;return a>0?`${n}h ${a}m`:`${n}h`}function Wt(t){if(!t||typeof t!="object"||Array.isArray(t))return null;let e=t.draining===!0,r=t.quiesced===!0,s=t.resuming===!0,n=t.reloading_all===!0,a=Array.isArray(t.reloading_modules)?t.reloading_modules.map(p=>String(p)).filter(p=>p.length>0):[],c=typeof t.quiesce_waiters=="number"&&t.quiesce_waiters>0?t.quiesce_waiters:0;if(!e&&!r&&!s&&!n&&a.length===0&&c===0)return null;let l=[];return r&&l.push("quiesced"),e&&l.push("draining"),s&&l.push("resuming"),n&&l.push("reloading_all"),a.length>0&&l.push(`reloading=[${a.join(", ")}]`),typeof t.epoch=="number"&&l.push(`epoch=${t.epoch}`),t.leased===!0&&l.push("leased"),c>0&&l.push(`waiters=${c}`),l.join(", ")}function Me(t,e=0){return typeof t=="number"&&Number.isFinite(t)?t:e}function Fr(t){let e=Number.isFinite(t)&&t>=0?Math.floor(t):0;if(e<60)return"<1m";let r=Math.floor(e/60);if(r<60)return`${r}m`;let s=Math.floor(r/60),n=r%60;return n>0?`${s}h ${n}m`:`${s}h`}function Be(t,e){if(!t)return{rawCount:0,unackedCount:0,unackedErrors:[]};let r=Array.isArray(t.recent_background_errors)?t.recent_background_errors:[],s=typeof t.background_error_count=="number"&&Number.isFinite(t.background_error_count)?Math.max(0,Math.floor(t.background_error_count)):r.length,a=!!(e&&typeof e.bootId=="string"&&e.bootId.length>0&&e.bootId===t.boot_id&&typeof e.ackCount=="number"&&Number.isFinite(e.ackCount)&&e.ackCount>=0&&e.ackCount<=s)?Math.floor(e.ackCount):0,c=Math.max(0,s-a);if(c===0)return{rawCount:s,unackedCount:0,unackedErrors:[]};let l=c>=r.length?r.slice():r.slice(r.length-c);return{rawCount:s,unackedCount:c,unackedErrors:l}}function Gt(t){let e=String(t.code??"BG_ERROR"),r=String(t.source_task??t.task_id??"unknown"),s=String(t.message??"").replace(/\s+/g," ").trim();return`${typeof t.ts_utc=="string"&&t.ts_utc?`[${t.ts_utc}] `:""}${e}: ${r}${s?` — ${s}`:""}`}function Yr(t,e){if(!t)return"";let r=[],s=Array.isArray(t.degraded_modules)?t.degraded_modules:[];s.length>0&&r.push(`Degraded modules: ${s.join(", ")}`);let{unackedCount:n,unackedErrors:a}=Be(t,e);for(let c of a)r.push(Gt(c));return n>a.length&&r.push(`(+${n-a.length} earlier errors omitted)`),r.join(`
`)}function Wo(t){return t.replace(/[`\\*_\[\]()]/g,"\\$&")}function Go(t){let e=String(t.code??"BG_ERROR").replace(/`/g,"'"),r=String(t.source_task??t.task_id??"unknown").replace(/`/g,"'"),s=String(t.message??"").replace(/\s+/g," ").trim();return`- ${typeof t.ts_utc=="string"&&t.ts_utc?`\`${t.ts_utc.replace(/`/g,"'")}\` `:""}\`${e}\` \`${r}\`${s?` — ${Wo(s)}`:""}`}function Ut(t,e,r=null,s){if(r==="reloading")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · RELOADING",tooltip:`**YS-Codebase Daemon** — Reloading workspace modules...

Click to open the YS-Codebase panel.`,severity:"normal"};if(r==="starting"||t==="CONNECTING")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · STARTING",tooltip:`**YS-Codebase Daemon** — Connecting...

Click to open the YS-Codebase panel.`,severity:"normal"};if(r==="stopping"||t==="STOPPING")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · STOPPING",tooltip:`**YS-Codebase Daemon** — Stopping...

Click to open the YS-Codebase panel.`,severity:"warning"};if(!e||t!=="ONLINE")return{text:"$(circle-slash) YSCB",collapsedTitle:"Daemon · OFFLINE",tooltip:["**YS-Codebase Daemon** — `OFFLINE`","","Daemon is sleeping (will not auto-wake).","","[$(play) Start Daemon](command:yscb.startDaemon) · [$(output) Latest Log](command:yscb.openLatestDaemonLog)"].join(`
`),severity:"normal"};let n=Math.round(Me(e.daemon_rss_mb)),a=e.idle_ttl_remaining_sec===null?"exempt":`~${Fr(Me(e.idle_ttl_remaining_sec))}`,c=Fr(Me(e.uptime_sec)),l=Array.isArray(e.degraded_modules)?e.degraded_modules:[],{unackedCount:p,unackedErrors:m}=Be(e,s),b=Array.isArray(e.active_locks)?e.active_locks:[],w=Array.isArray(e.active_tier1_workers)?e.active_tier1_workers:[],y=Math.max(Me(e.total_in_flight_tasks),Array.isArray(e.in_flight_tasks)?e.in_flight_tasks.length:0),C=Me(e.active_foreground_calls)+Me(e.active_background_turns),I=Wt(e.quiesce_state),_=e.quiesce_state,N=String(e.state||"UNKNOWN").toUpperCase(),V=N==="RELOADING"||!!(_&&typeof _=="object"&&!Array.isArray(_)&&(_.reloading_all===!0||Array.isArray(_.reloading_modules)&&_.reloading_modules.length>0)),L=!V&&(y>0||C>0||N!=="READY"),v=[];l.length>0&&v.push(`degraded:${l.length}`),p>0&&v.push(`bgErr:${p}`);let x="normal",U=V||L?"$(sync~spin)":"$(pulse)";v.length>0?(x="error",U="$(error)"):I&&!V&&(x="warning",U="$(debug-pause)");let oe=`${U} YSCB`,ne=V?`Daemon · RELOADING (${n}M)`:L?`Daemon · RUNNING (${n}M)`:v.length>0?`Daemon · ${N} (${v.join(", ")})`:`Daemon · READY (${n}M)`;if(v.length>0){let q=[`**YS-Codebase Daemon** — \`${l.length>0?"DEGRADED":"ERROR"}\` (\`${e.pid}:${e.port}\`)`,""];l.length>0&&q.push(`- **Degraded**: \`${l.join(", ")}\``);let K=m.slice(-6).reverse();for(let ie of K)q.push(Go(ie));p>K.length?q.push(`- _… +${p-K.length} more background error(s)_`):p>0&&K.length===0&&q.push(`- ${p} background error(s) recorded (open Daemon Log for details).`);let z=["[$(copy) Copy](command:yscb.copyDaemonErrors)"];return p>0&&z.push("[$(close) Close](command:yscb.dismissDaemonErrors)"),z.push("[$(output) Daemon Log](command:yscb.openLatestDaemonLog)"),q.push("",z.join(" · ")),{text:oe,collapsedTitle:ne,tooltip:q.join(`
`),severity:x}}let se=[`**YS-Codebase Daemon** — \`${V?"RELOAD":L?"RUNNING":N}\``,"",`- **PID / Port**: \`${e.pid}\` / \`${e.port}\``,`- **Memory / Uptime**: \`~${n} MiB\` · \`${c}\``,`- **Idle TTL**: \`${a}\``,`- **Tasks**: handled \`${Me(e.tasks_handled)}\` · in-flight \`${y}\` · workers \`${w.length}\``,`- **Health**: locks \`${b.length}\` · degraded \`${l.length}\` · bg errors \`${p}\``];return I&&se.push(`- **Quiesce**: \`${I}\``),se.push("","[$(refresh) Reload](command:yscb.reloadDaemon) · [$(debug-stop) Stop](command:yscb.stopDaemon) · [$(output) Daemon Log](command:yscb.openLatestDaemonLog)"),{text:oe,collapsedTitle:ne,tooltip:se.join(`
`),severity:x}}function re(t,e=0){return typeof t=="number"&&Number.isFinite(t)?t:e}function zt(t,e,r,s,n,a,c){let l=Object.entries(a).map(([T,M])=>({scheme:T,rel:M})),p=[...s].sort((T,M)=>M.duration_ms-T.duration_ms).slice(0,8).map(T=>({taskId:T.task_id,avgMs:T.duration_ms,count:T.count,sourceUri:T.source_uri}));if(!e||t!=="ONLINE"){let T=r==="starting"||t==="CONNECTING"?"STARTING":r==="stopping"||t==="STOPPING"?"STOPPING":"OFFLINE";return{connectionState:t,busyAction:r,online:!1,badgeText:T,badgeTone:T==="OFFLINE"?"muted":"yellow",pidPort:"-",memoryValue:"-",memorySub:"-",uptimeValue:"-",tasksValue:"0",healthValue:"-",healthSub:"0L · 0E",healthTone:"muted",unackedErrorCount:0,errorEntries:[],inFlightCount:0,inFlightTask:"",inFlightTooltip:"Daemon is sleeping (zero auto-wake).",alerts:[],workers:[],schedules:[],perfRows:p,logs:n,uriSpaces:l}}let m=e.quiesce_state,b=Wt(m),w=String(e.state||"UNKNOWN").toUpperCase(),y=r==="reloading"||w==="RELOADING"||!!(m&&typeof m=="object"&&!Array.isArray(m)&&(m.reloading_all===!0||Array.isArray(m.reloading_modules)&&m.reloading_modules.length>0)),C=Array.isArray(e.in_flight_tasks)?e.in_flight_tasks:[],I=Math.max(re(e.total_in_flight_tasks),C.length),_=re(e.queued_background_events),N=re(e.active_foreground_calls)+re(e.active_background_turns),V=!y&&(I>0||N>0||w!=="READY"),L=Array.isArray(e.degraded_modules)?e.degraded_modules:[],{unackedCount:v,unackedErrors:x}=Be(e,c),U=Array.isArray(e.active_locks)?e.active_locks:[],oe=Array.isArray(e.active_tier1_workers)?e.active_tier1_workers:[],ne=Array.isArray(e.periodic_schedules)?e.periodic_schedules:[],Y=y?"RELOAD":V?"RUNNING":w,se="green";L.length>0||v>0?(L.length>0&&(Y="DEGRADED"),se="red"):(y||b)&&(se="yellow");let Ve=oe.reduce((T,M)=>T+re(M.rss_mb),0),q=oe.length>0?`+${Ve.toFixed(0)}M · ${oe.length}w`:"daemon",K=[],z=[];for(let T of L){let M=`Degraded: ${T}`;K.push({tone:"red",icon:"error",text:M}),z.push(M)}b&&K.push({tone:"yellow",icon:"debug-pause",text:`Quiesce: ${b}`});for(let T of x.slice(-6).reverse()){let M=Gt(T);K.push({tone:"red",icon:"error",text:M}),z.push(M)}v>0&&x.length===0?z.push(`${v} background error(s) recorded.`):v>Math.min(x.length,6)&&z.push(`… +${v-Math.min(x.length,6)} more background error(s)`);for(let T of U.slice(0,6)){let M=T,ve=`Lock ${String(M.resource_key??M.name??"?")} [${String(M.mode??"locked")}]`;K.push({tone:"yellow",icon:"lock",text:ve})}let ie=C.map(T=>{let M=T,ve=String(M.task_id??"unknown"),Je=String(M.priority??"fg"),Ne=Math.round(re(M.elapsed_ms));return{taskId:ve,prio:Je,elapsed:Ne}}),be=I+_,ye="";ie.length>0?ye=ie[0].taskId:_>0?ye="queued":y?ye="reloading":w!=="READY"?ye=w.toLowerCase():N>0&&(ye="background");let Te=ie.map((T,M)=>`${M+1}. ${T.taskId} [${T.prio}] ${T.elapsed}ms`);I>ie.length&&Te.push(`… +${I-ie.length} more active`),_>0&&Te.push(`Queued background events: ${_}`);let Oe=Te.length>0?Te.join(`
`):y?"Daemon is reloading modules.":w!=="READY"?`Daemon phase: ${w}`:N>0?`Active daemon turns: ${N}`:"No active or queued tasks.",Xe=oe.map(T=>{let M=T,ve=String(M.group??M.venv_group??"worker"),Je=re(M.pid),Ne=re(M.rss_mb).toFixed(1),wt=re(M.peak_rss_mb).toFixed(0),we=re(M.recycle_count);return{group:ve,meta:`${Je} · ${Ne}M/${wt}M${we>0?` r${we}`:""}`}}),He=ne.map(T=>{let M=T.next_due_in_sec===null?"":` · ${Jt(T.next_due_in_sec)}`,ve=T.in_flight?"RUN":T.enabled?"ON":"OFF";return{taskId:T.task_id,enabled:T.enabled,meta:`${ve} ${Math.round(T.interval_sec)}s${M}`}});return{connectionState:t,busyAction:r,online:!0,badgeText:Y,badgeTone:se,pidPort:`${e.pid}:${e.port}`,memoryValue:`${re(e.daemon_rss_mb).toFixed(1)} MiB`,memorySub:q,uptimeValue:Jt(re(e.uptime_sec)),tasksValue:String(re(e.tasks_handled)),healthValue:L.length>0?"DEGRADED":v>0?"ERROR":b?"QUIESCED":"OK",healthSub:`${U.length}L · ${v}E`,healthTone:L.length>0||v>0?"red":b?"yellow":"",unackedErrorCount:v,errorEntries:z,inFlightCount:be,inFlightTask:ye,inFlightTooltip:Oe,alerts:K,workers:Xe,schedules:He,perfRows:p,logs:n,uriSpaces:l}}var Yt=`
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
#yscb-err-card {
  position: fixed; z-index: 10000; display: none;
  max-width: calc(100vw - 12px); min-width: 190px;
  padding: 6px 8px; border-radius: 4px;
  font-size: 11px; line-height: 1.38;
  background: var(--vscode-editorHoverWidget-background, #252526);
  color: var(--vscode-editorHoverWidget-foreground, var(--vscode-foreground));
  border: 1px solid var(--vscode-testing-iconFailed, #f14c4c);
  box-shadow: 0 4px 12px rgba(0,0,0,0.42);
}
#yscb-err-card.show { display: block; }
.err-card-hdr {
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  margin-bottom: 4px; padding-bottom: 4px;
  border-bottom: 1px solid var(--vscode-widget-border, rgba(128,128,128,0.28));
}
.err-card-title { font-size: 10.5px; font-weight: 700; color: var(--vscode-testing-iconFailed, #f14c4c); letter-spacing: 0.3px; text-transform: uppercase; }
.err-card-actions { display: inline-flex; align-items: center; gap: 4px; }
.err-act-btn {
  display: inline-flex; align-items: center; gap: 3px;
  padding: 1.5px 5px; border-radius: 3px; font-size: 10.5px; cursor: pointer;
  border: 1px solid var(--vscode-widget-border, rgba(128,128,128,0.32));
  background: rgba(128,128,128,0.12); color: var(--vscode-foreground);
}
.err-act-btn:hover { background: var(--vscode-list-hoverBackground); border-color: var(--vscode-focusBorder); }
.err-act-btn svg { width: 11px; height: 11px; display: block; }
.err-card-list { max-height: 150px; overflow-y: auto; user-select: text; font-family: var(--vscode-editor-font-family, monospace); font-size: 10.5px; }
.err-card-line { padding: 2px 0; word-break: break-word; border-bottom: 1px solid rgba(128,128,128,0.12); }
.err-card-line:last-child { border-bottom: none; }
.kpi.has-err { border-color: rgba(241,76,76,0.45); cursor: pointer; }
`,qt=`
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
  "copy": '<rect x="5" y="5" width="8" height="8" rx="1" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M3 10.5V3.5A1 1 0 0 1 4 2.5h7" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>',
  "close": '<path d="M4.2 4.2l7.6 7.6M11.8 4.2l-7.6 7.6" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>',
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
`,Uo=`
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
`;function qr(t){return`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${t}'; script-src 'nonce-${t}';">
<style nonce="${t}">${Yt}</style>
</head>
<body>
<div id="root"><div class="empty-msg">Loading Daemon status…</div></div>
<script nonce="${t}">
const vscode = acquireVsCodeApi();
function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
${qt}
${Uo}
let errCardEl = null;
let errShowTimer = null;
let errHideTimer = null;
let lastErrPayload = null;
function ensureErrCard() {
  if (!errCardEl) {
    errCardEl = document.createElement("div");
    errCardEl.id = "yscb-err-card";
    errCardEl.addEventListener("mouseenter", () => {
      if (errHideTimer !== null) { clearTimeout(errHideTimer); errHideTimer = null; }
    });
    errCardEl.addEventListener("mouseleave", () => scheduleHideErrCard(160));
    errCardEl.addEventListener("click", (e) => {
      const btn = e.target && e.target.closest ? e.target.closest("[data-err-act]") : null;
      if (!btn) return;
      const act = btn.getAttribute("data-err-act");
      if (act === "copy") {
        vscode.postMessage({ type: "copyDaemonErrors" });
        btn.setAttribute("data-copied", "1");
        setTimeout(() => { if (btn && btn.isConnected) btn.removeAttribute("data-copied"); }, 1200);
      } else if (act === "close") {
        hideErrCardNow();
        vscode.postMessage({ type: "dismissDaemonErrors" });
      }
    });
    document.body.appendChild(errCardEl);
  }
  return errCardEl;
}
function hideErrCardNow() {
  if (errShowTimer !== null) { clearTimeout(errShowTimer); errShowTimer = null; }
  if (errHideTimer !== null) { clearTimeout(errHideTimer); errHideTimer = null; }
  if (errCardEl) errCardEl.classList.remove("show");
}
function scheduleHideErrCard(ms) {
  if (errShowTimer !== null) { clearTimeout(errShowTimer); errShowTimer = null; }
  if (errHideTimer !== null) clearTimeout(errHideTimer);
  errHideTimer = setTimeout(() => { errHideTimer = null; hideErrCardNow(); }, ms);
}
function showErrCardFor(anchorEl) {
  if (!lastErrPayload || !Array.isArray(lastErrPayload.errorEntries) || lastErrPayload.errorEntries.length === 0) {
    hideErrCardNow();
    return;
  }
  hideTip();
  const card = ensureErrCard();
  const canDismiss = Number(lastErrPayload.unackedErrorCount) > 0;
  let inner = '<div class="err-card-hdr"><span class="err-card-title">' + esc(lastErrPayload.healthValue) + ' Log</span><span class="err-card-actions">'
    + '<button class="err-act-btn" type="button" data-err-act="copy"><svg viewBox="0 0 16 16" aria-hidden="true">' + SVG_PATHS["copy"] + '</svg>Copy</button>'
    + (canDismiss ? '<button class="err-act-btn" type="button" data-err-act="close"><svg viewBox="0 0 16 16" aria-hidden="true">' + SVG_PATHS["close"] + '</svg>Close</button>' : '')
    + '</span></div><div class="err-card-list">';
  for (const line of lastErrPayload.errorEntries) {
    inner += '<div class="err-card-line">' + esc(line) + '</div>';
  }
  inner += '</div>';
  card.innerHTML = inner;
  card.classList.add("show");
  const rect = anchorEl.getBoundingClientRect();
  const cw = card.offsetWidth;
  const ch = card.offsetHeight;
  let left = Math.max(6, Math.min(rect.right - cw, window.innerWidth - cw - 6));
  let top = rect.bottom + 4;
  if (top + ch > window.innerHeight - 4) top = Math.max(4, rect.top - ch - 4);
  card.style.left = left + "px";
  card.style.top = top + "px";
}
function renderDaemon(p) {
  lastErrPayload = p;
  const wasTipShown = Boolean(tipEl && tipEl.classList.contains("show"));
  const wasErrShown = Boolean(errCardEl && errCardEl.classList.contains("show"));
  const root = document.getElementById("root");
  const leftMeta = p.online
    ? (p.pidPort + ' · ' + p.uptimeValue)
    : '- · -';
  const hasErr = Array.isArray(p.errorEntries) && p.errorEntries.length > 0;
  let html = '<div class="card">'
    + '<div class="hero-top">'
    + '<span class="mono-sub">' + esc(leftMeta) + '</span>'
    + badgeHtml(p.badgeText, p.badgeTone)
    + '</div>'
    + '<div class="kpi-grid">'
    + '<div class="kpi"><div class="kpi-top"><span class="kpi-lbl">MEM</span><span class="kpi-sub">' + esc(p.memorySub) + '</span></div><div class="kpi-val' + (p.online ? '' : ' tone-muted') + '">' + esc(p.memoryValue) + '</div></div>'
    + '<div class="kpi' + (hasErr ? ' has-err' : '') + '"' + (hasErr ? ' data-err-anchor="1"' : '') + '><div class="kpi-top"><span class="kpi-lbl">HEALTH</span><span class="kpi-sub">' + esc(p.healthSub) + '</span></div><div class="kpi-val-row"><span class="kpi-val' + (p.healthTone ? ' tone-' + esc(p.healthTone) : '') + '">' + esc(p.healthValue) + '</span><span class="kpi-sub">' + esc(p.tasksValue + 'T') + '</span></div></div>'
    + '</div></div>';

  const countSuffix = p.inFlightTask ? ('| ' + p.inFlightCount) : String(p.inFlightCount);
  html += '<div class="section-box" data-tip="' + esc(p.inFlightTooltip) + '">'
    + '<div class="if-inline">'
    + '<span class="if-hdr">In-Flight</span>'
    + '<span class="if-task">' + esc(p.inFlightTask) + '</span>'
    + '<span class="if-num">' + esc(countSuffix) + '</span>'
    + '</div></div>';
  root.innerHTML = html;
  const errAnchor = root.querySelector("[data-err-anchor]");
  if (errAnchor) {
    errAnchor.addEventListener("mouseenter", () => {
      if (errHideTimer !== null) { clearTimeout(errHideTimer); errHideTimer = null; }
      if (errCardEl && errCardEl.classList.contains("show")) return;
      if (errShowTimer !== null) clearTimeout(errShowTimer);
      errShowTimer = setTimeout(() => { errShowTimer = null; showErrCardFor(errAnchor); }, 250);
    });
    errAnchor.addEventListener("mouseleave", () => scheduleHideErrCard(220));
    errAnchor.addEventListener("click", () => showErrCardFor(errAnchor));
    if (wasErrShown) showErrCardFor(errAnchor);
  } else {
    hideErrCardNow();
  }
  if (wasTipShown && !hasErr) {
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
</html>`}function Kr(t){return`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${t}'; script-src 'nonce-${t}';">
<style nonce="${t}">${Yt}</style>
</head>
<body>
<div id="root"><div class="empty-msg">Loading Daemon profiling…</div></div>
<script nonce="${t}">
const vscode = acquireVsCodeApi();
const openState = new Map();
function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
${qt}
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
</html>`}function Xr(t,e){let r=new Map;t&&(r.set("__header__",{id:"__header__",label:t.title,command:t.command??null,resource_uri:t.resource_uri??null,resource_kind:t.resource_kind??"",action_ids:t.action_ids??[],action_args:t.action_args??{}}),t.breadcrumb_label&&r.set("__breadcrumb__",{id:"__breadcrumb__",label:t.breadcrumb_label,command:t.breadcrumb_command??null,resource_uri:t.breadcrumb_resource_uri??t.breadcrumb_command?.target_uri??null,resource_kind:"file"}));let s=n=>{for(let a of n)r.set(a.id,a),Array.isArray(a.children)&&a.children.length>0&&s(a.children)};return s(e),r}function Qr(t,e){return`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${t}'; script-src 'nonce-${t}';">
<style nonce="${t}">${Yt}</style>
</head>
<body>
<div id="root"><div class="empty-msg">Loading…</div></div>
<script nonce="${t}">
const vscode = acquireVsCodeApi();
const openState = new Map();
function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
${qt}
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
</html>`}var Zr=Q(require("node:crypto"));function zo(t){return["--cold","--json","config","inspect","--",t]}function Yo(t,e,r,s){return["--cold","--json","config","set",...s?["--local"]:[],"--",t,e,JSON.stringify(r)]}function qo(t,e){return["--cold","--json","config","unset","--local","--",t,e]}function Fe(t,e,r,s){if(!t||typeof t!="object"||Array.isArray(t)||r>16)return!1;let n=t;if(n.writeOnly===!0||n["x-yscb-secret"]===!0)return!0;if(typeof n.$ref=="string"){let a=n.$ref;if(!s.has(a)){let c=/^#\/(?:\$defs|definitions)\/(.+)$/.exec(a),l=e.$defs??e.definitions;if(c&&l&&typeof l=="object"&&Object.prototype.hasOwnProperty.call(l,c[1])){let p=new Set(s);if(p.add(a),Fe(l[c[1]],e,r+1,p))return!0}}}for(let a of["properties","patternProperties"]){let c=n[a];if(c&&typeof c=="object"&&!Array.isArray(c)){for(let l of Object.values(c))if(Fe(l,e,r+1,s))return!0}}for(let a of["additionalProperties","items"]){let c=n[a];if(c&&typeof c=="object"){if(Array.isArray(c)){for(let l of c)if(Fe(l,e,r+1,s))return!0}else if(Fe(c,e,r+1,s))return!0}}for(let a of["anyOf","oneOf","allOf"]){let c=n[a];if(Array.isArray(c)){for(let l of c)if(Fe(l,e,r+1,s))return!0}}return!1}function eo(t,e){if(!t||typeof t!="object")return!1;let r=t.properties;return!r||typeof r!="object"||Array.isArray(r)||!Object.prototype.hasOwnProperty.call(r,e)?!1:Fe(r[e],t,0,new Set)}async function Kt(t){if(t.rpc.getState()==="ONLINE"){let s=await t.rpc.callTask("core.config.inspect",{module:t.modId},{priority:"background",allowConditional:!1}),n=Se(s),a=qe(n,"data")??n;if(a)return{mode:"online",data:a}}if(t.loadLocalWhileSleeping){let s=await t.headless.run(zo(t.modId),!1),n=JSON.parse(s.stdout);if("ok"in n&&n.ok!==!0){let l=n.error,p=typeof l?.message=="string"?l.message:"Cold config inspect failed.";throw new Error(p)}let a=n.value&&typeof n.value=="object"&&!Array.isArray(n.value)?n.value:void 0;return{mode:"cold_local",data:a?.data??a??n.data??n}}let{schema:e,projectLayer:r}=Lr(t.realProjectRoot,t.realYscbRoot,t.modId);return{mode:"offline",data:{module:t.modId,effective:r,schema:e,project_layer:r,local_layer:void 0,configured_local_secrets:void 0}}}async function Xt(t){if(t.isSecret){if(t.typedValue===""||t.typedValue===null)return{skipped:!0,transport:"none"};t.rpc.getState()!=="ONLINE"&&(t.onStatus?.("Starting daemon to store secret securely..."),await t.headless.run(["--json","daemon","start"],!1),await t.rpc.waitForOnline(t.wakeTimeoutMs??1e4))}if(t.isSecret||t.rpc.getState()==="ONLINE"){let e=await t.rpc.callTask("core.config.set",{module:t.modId,key:t.key,value:JSON.stringify(t.typedValue),local:t.isSecret||t.local},{priority:"foreground",allowConditional:!0});return Se(e),{transport:"rpc"}}return await t.headless.run(Yo(t.modId,t.key,t.typedValue,t.local),!1),{transport:"cold_cli"}}async function Qt(t){if(t.rpc.getState()==="ONLINE"){let e=await t.rpc.callTask("core.config.unset",{module:t.modId,key:t.key,local:!0},{priority:"foreground",allowConditional:!0});return Se(e),{transport:"rpc"}}return await t.headless.run(qo(t.modId,t.key),!1),{transport:"cold_cli"}}function Ke(){return Zr.randomBytes(16).toString("base64url")}function to(t,e,r){let s=JSON.stringify(r).replace(/</g,"\\u003c").replace(/>/g,"\\u003e"),n=e.replace(/[<>&"']/g,"");return`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-${t}'; style-src 'nonce-${t}';" />
<title>YSCB Config: ${n}</title>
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
      <h2>${n}</h2>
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
</html>`}function ro(t){return{run:(e,r=!1)=>{let s=t.resolvePy();return Tr({pythonExe:s.executable,launcherFlags:s.launcherFlags,realYscbEntryPath:t.realYscbEntryPath,realHostDir:t.realHostDir,argv:e,agentEnvPrefixes:t.agentEnvPrefixes,isSecret:r})}}}var vt=class{constructor(e=new Set){this.allowedActionIds=e}emitter=new d.EventEmitter;onDidChangeTreeData=this.emitter.event;nodes=[];setNodes(e){this.nodes=e,this.emitter.fire()}getTreeItem(e){let s=Array.isArray(e.children)&&e.children.length>0?e.expanded?d.TreeItemCollapsibleState.Expanded:d.TreeItemCollapsibleState.Collapsed:d.TreeItemCollapsibleState.None,n=new d.TreeItem(e.label,s);if(n.id=e.id,n.description=e.description,n.tooltip=e.tooltip||e.description||e.label,e.icon){let c={green:"testing.iconPassed",yellow:"list.warningForeground",red:"testing.iconFailed",blue:"textLink.foreground",muted:"disabledForeground"},l=e.icon_color?c[e.icon_color]:void 0;n.iconPath=l?new d.ThemeIcon(e.icon,new d.ThemeColor(l)):new d.ThemeIcon(e.icon)}e.command&&(n.command={command:"yscb._dispatchNodeCommand",title:e.label,arguments:[e.command]});let a=Jr(e,this.allowedActionIds);return a&&(n.contextValue=a),n}getChildren(e){return e?e.children??[]:this.nodes}dispose(){this.emitter.dispose()}};function yt(t){try{return no.createHash("sha256").update(ge.readFileSync(t)).digest("hex")}catch{return null}}function Ko(t){let e=d.window.createOutputChannel("YS-Codebase");t.subscriptions.push(e);let r=t.extensionPath,s=B.join(r,"yscb-workspace.json"),n=Re(s),a=d.workspace.workspaceFolders?.[0];if(!n||!a){e.appendLine("[yscb] Missing yscb-workspace.json or workspace folder; standing by.");return}let c=yt(B.join(r,"package.json")),l=yt(B.join(r,"dist","extension.js")),p="",m=o=>{let i=o!==void 0?o:Re(s);if(!i)return;let u=yt(B.join(r,"package.json")),f=yt(B.join(r,"dist","extension.js")),g=c!==null&&u!==null&&u!==c||l!==null&&f!==null&&f!==l,h=u!==null&&u!==i.package_json_sha256||f!==null&&f!==i.extension_bundle_sha256;if(g||h){let E=`${u??""}:${f??""}:${i.package_json_sha256}:${i.extension_bundle_sha256}`;if(E===p)return;p=E,e.appendLine("[yscb] Extension manifest or bundle updated on disk; reload window recommended."),d.window.showInformationMessage("YSCB workspace extension updated. Reload window to apply.","Reload Window").then(S=>{S==="Reload Window"&&d.commands.executeCommand("workbench.action.reloadWindow")})}};m();let b=ge.realpathSync.native(a.uri.fsPath),w=ge.realpathSync.native(B.resolve(b,n.host_dir_rel)),y=ge.realpathSync.native(B.resolve(b,n.yscb_root_rel)),C=B.resolve(b,n.yscb_entry_rel),I=B.join(y,".cache","daemon","daemon.json"),_={realProjectRoot:b,realHostDir:w,realYscbRoot:y,uriMounts:n.uri_mounts??{project:"."}},N=new it,V=()=>{let o=d.workspace.getConfiguration("python").get("defaultInterpreterPath")??"";return N.resolve(w,n.python_executable_hint,o)},L=ro({resolvePy:V,realYscbEntryPath:C,realHostDir:w,agentEnvPrefixes:n.agent_env_prefixes??[]}),v=new ut(I,y,w,o=>e.appendLine(`[rpc] ${o}`));t.subscriptions.push({dispose:()=>v.dispose()});let x=new gt;t.subscriptions.push({dispose:()=>x.dispose()});let U=new bt,oe=new Map,ne=o=>{if(!o||typeof o!="object")return;let i=o;if(typeof i.yscbViewId=="string"&&typeof i.yscbNodeId=="string")return oe.get(i.yscbViewId)?.get(i.yscbNodeId);if(typeof i.id=="string"&&typeof i.label=="string")return o},Y=null,se=!1,Ve=!1,q=null,K=o=>{q&&(clearTimeout(q),q=null),Ve!==o&&(Ve=o,d.commands.executeCommand("setContext","yscb.daemonHover",o))};t.subscriptions.push({dispose:()=>K(!1)}),d.commands.executeCommand("setContext","yscb.daemonHover",!1);let z=null,ie=!1,be=null,ye="",Te="",Oe=(o=!1)=>{if(be){if(Y&&se){let i=be,u=JSON.stringify([i.online,i.pidPort,i.uptimeValue,i.badgeText,i.badgeTone,i.memorySub,i.memoryValue,i.healthSub,i.healthTone,i.healthValue,i.unackedErrorCount,i.errorEntries,i.tasksValue,i.inFlightTask,i.inFlightCount,i.inFlightTooltip]);(o||u!==ye)&&(ye=u,Y.webview.postMessage({type:"daemonState",payload:be}))}if(z&&ie){let i=be,u=JSON.stringify([i.online,i.alerts,i.workers,i.schedules,i.perfRows,i.logs,i.uriSpaces]);(o||u!==Te)&&(Te=u,z.webview.postMessage({type:"daemonState",payload:be}))}}},Xe=async()=>{},He=()=>{},T=async()=>{},M=async()=>{},ve={resolveWebviewView(o){Y=o,se=!1,o.webview.options={enableScripts:!0},o.webview.html=qr(Ke()),o.webview.onDidReceiveMessage(i=>{if(i?.type==="ready")se=!0,Oe(!0);else if(i?.type==="copyDaemonErrors")T();else if(i?.type==="dismissDaemonErrors")M();else if(i?.type==="hover")if(i.active===!0)K(!0);else{q&&clearTimeout(q);let u=i.towardHeader===!0?2500:150;q=setTimeout(()=>{q=null,K(!1)},u)}}),o.onDidChangeVisibility(()=>{He(),o.visible?x.triggerNow("builtin:daemon"):K(!1)}),o.onDidDispose(()=>{K(!1),Y===o&&(Y=null,se=!1)}),He()}},Je={resolveWebviewView(o){z=o,ie=!1,o.webview.options={enableScripts:!0},o.webview.html=Kr(Ke()),o.webview.onDidReceiveMessage(async i=>{i?.type==="ready"?(ie=!0,Oe(!0),x.triggerNow("builtin:daemon")):i?.type==="openUri"&&typeof i.uri=="string"&&await Xe({kind:"open_file",target_uri:i.uri})}),o.onDidChangeVisibility(()=>{o.visible&&x.triggerNow("builtin:daemon")}),o.onDidDispose(()=>{z===o&&(z=null,ie=!1)})}},Ne=new vt(new Set(["hide_module","unhide_module"]));t.subscriptions.push(d.window.registerWebviewViewProvider("yscb.daemonRuntime",ve,{webviewOptions:{retainContextWhenHidden:!1}}),d.window.registerWebviewViewProvider("yscb.daemonProfiling",Je,{webviewOptions:{retainContextWhenHidden:!1}}),Ne);let wt=d.window.createTreeView("yscb.modulesConfig",{treeDataProvider:Ne}),we=d.window.createStatusBarItem(d.StatusBarAlignment.Left,100);we.command="workbench.view.extension.yscb-explorer",we.show(),t.subscriptions.push(wt,we);let X=null,H=new Set(Array.isArray(n.hidden_modules)?n.hidden_modules:[]),We=new Set(H),Ie=0,Ge=0,er=Promise.resolve(),so=new mt(y),xt=new at(y),Qe=[],kt=[],St=[],De=()=>{},Z=null,_t=new Map;t.subscriptions.push(d.window.onDidCloseTerminal(o=>{let i=_t.get(o);i!==void 0&&(_t.delete(o),o.exitStatus&&o.exitStatus.code&&o.exitStatus.code!==0&&d.window.showWarningMessage(`YSCB task '${i}' exited with code ${o.exitStatus.code}.`),x.triggerNow("builtin:daemon"))}));let Ze=(o,i)=>{let u=V(),f=process.platform==="win32"?"windows":process.platform==="darwin"?"osx":"linux",g=d.workspace.getConfiguration("terminal.integrated").get(`env.${f}`)??{},h=d.window.createTerminal({name:`YSCB: ${o}`,shellPath:u.executable,shellArgs:[...u.launcherFlags,C,...i],cwd:w,env:Er(process.env,g,n.agent_env_prefixes??[])});_t.set(h,o),h.show(!1)},tr=async o=>{let i=d.window.createWebviewPanel(`yscbConfig.${o}`,`YSCB Config: ${o}`,d.ViewColumn.Active,{enableScripts:!0,retainContextWhenHidden:!1}),u=!1;i.onDidDispose(()=>{u=!0});let f=k=>{u||i.webview.postMessage(k)},g=Ke(),h;try{h=await Kt({modId:o,rpc:v,realProjectRoot:b,realYscbRoot:y,headless:L})}catch(k){u||i.dispose(),d.window.showErrorMessage(k instanceof Error?k.message:String(k));return}if(u)return;let E=h.mode==="cold_local",S=h.data.schema,R=(k,O)=>{o==="vscode-support"&&k==="hidden_modules"&&Array.isArray(O.data.effective?.hidden_modules)&&(H=new Set(O.data.effective.hidden_modules.filter(J=>typeof J=="string")),We=new Set(H),De())},F=async k=>{let O=await Kt({modId:o,rpc:v,realProjectRoot:b,realYscbRoot:y,loadLocalWhileSleeping:(E||k)&&v.getState()!=="ONLINE",headless:L});return O.mode==="cold_local"&&(E=!0),O.data.schema&&(S=O.data.schema),O};i.webview.html=to(g,o,h),i.webview.onDidReceiveMessage(async k=>{if(!u)try{if(k.type==="loadLocal"){E=!0;let O=await F(!0);f({type:"state",payload:O})}else if(k.type==="save"&&typeof k.key=="string"){let O=eo(S,k.key)||!!k.isSecret,J=O||!!k.local;await Xt({modId:o,key:k.key,typedValue:k.value,local:J,isSecret:O,rpc:v,headless:L,onStatus:ue=>f({type:"status",text:ue})});let ae=await F(J);R(k.key,ae),f({type:"state",payload:ae})}else if(k.type==="clearSecret"&&typeof k.key=="string"){if(await d.window.showWarningMessage(`Clear local secret '${o}.${k.key}'?`,{modal:!0},"Clear")!=="Clear"||u)return;await Qt({modId:o,key:k.key,rpc:v,headless:L});let J=await F(!0);f({type:"state",payload:J})}else if(k.type==="unsetLocal"&&typeof k.key=="string"){await Qt({modId:o,key:k.key,rpc:v,headless:L});let O=await F(!0);R(k.key,O),f({type:"state",payload:O}),f({type:"status",text:`Reset '${k.key}' local override.`})}}catch(O){let J=O instanceof Error?O.message:String(O);f({type:"status",text:`Error: ${J}`})}})},_e=async(o,i,u)=>{if(i)try{let f=de(i,_);if(!f.exists){d.window.showInformationMessage(`File does not exist yet: ${f.relPath}`);return}let g=d.Uri.file(f.realPath);if(o==="open_file"){let h=await d.workspace.openTextDocument(g),E=await d.window.showTextDocument(h);if(typeof u=="number"&&u>=1){let S=new d.Position(u-1,0);E.selection=new d.Selection(S,S),E.revealRange(new d.Range(S,S))}}else if(o==="open_preview")if(f.realPath.toLowerCase().endsWith(".md"))await d.commands.executeCommand("markdown.showPreview",g);else{let h=await d.workspace.openTextDocument(g);await d.window.showTextDocument(h)}else if(o==="open_preview_side")if(f.realPath.toLowerCase().endsWith(".md"))await d.commands.executeCommand("markdown.showPreviewToSide",g);else{let h=await d.workspace.openTextDocument(g);await d.window.showTextDocument(h,d.ViewColumn.Beside)}else if(o==="reveal_in_explorer")await d.commands.executeCommand("revealInExplorer",g);else if(o==="copy_relative_path"){let h=B.relative(b,f.realPath).replace(/\\/g,"/");await d.env.clipboard.writeText(h||".")}else o==="copy_path"&&await d.env.clipboard.writeText(f.realPath)}catch(f){d.window.showErrorMessage(f instanceof Error?f.message:String(f))}},et=async o=>{try{if(o.kind==="open_file"&&o.target_uri)await _e(o.preview===!0?"open_preview":"open_file",o.target_uri,o.line);else if(o.kind==="open_git_diff"&&o.target_uri){let i=de(o.target_uri,_),u=d.Uri.file(i.realPath);try{await d.commands.executeCommand("git.openChange",u)}catch{if(!i.exists){d.window.showInformationMessage(`File does not exist yet: ${i.relPath}`);return}let f=await d.workspace.openTextDocument(u);await d.window.showTextDocument(f)}}else if(o.kind==="open_diff"&&o.left_uri&&o.right_uri){let i=de(o.left_uri,_),u=de(o.right_uri,_);if(!i.exists||!u.exists){d.window.showInformationMessage(`File does not exist yet: ${i.exists?u.relPath:i.relPath}`);return}await d.commands.executeCommand("vscode.diff",d.Uri.file(i.realPath),d.Uri.file(u.realPath),`${i.relPath} ↔ ${u.relPath}`)}else if(o.kind==="open_config"&&o.target_module)await tr(o.target_module);else if(o.kind==="run_task"&&o.task_id){let i=xt.lookup(o.task_id);Ze(o.task_id,dt(o.task_id,o.args,i))}else if(o.kind==="pick_and_run"&&o.task_id&&o.pick_arg_key&&Array.isArray(o.pick_items)){let i=await d.window.showQuickPick(o.pick_items.map(g=>({label:g.label,description:g.description,value:g.value})),{placeHolder:o.pick_placeholder||"Select option"});if(!i)return;let u={...o.args??{},[o.pick_arg_key]:i.value},f=xt.lookup(o.task_id);Ze(o.task_id,dt(o.task_id,u,f))}}catch(i){d.window.showErrorMessage(i instanceof Error?i.message:String(i))}};Xe=et,t.subscriptions.push(d.commands.registerCommand("yscb._dispatchNodeCommand",et));let rr="yscb.daemonErrorAck",Ce=t.workspaceState.get(rr,null)??null,or="",nr="",sr=null,ir=null,ar=o=>{if(!Y)return;Y.description=void 0;let i=Y.visible?"Daemon & Runtime":o;Y.title!==i&&(Y.title=i)};He=()=>{let o=Ut(v.getState(),Z,X,Ce);ar(o.collapsedTitle)};let xe=()=>{let o=v.getState(),i=o==="ONLINE";ir!==i&&(ir=i,d.commands.executeCommand("setContext","yscb.daemonOnline",i));let u=Ut(o,Z,X,Ce);if(ar(u.collapsedTitle),u.text!==or&&(or=u.text,we.text=u.text),u.tooltip!==nr){nr=u.tooltip;let f=new d.MarkdownString(u.tooltip,!0);f.isTrusted=!0,we.tooltip=f}u.severity!==sr&&(sr=u.severity,we.backgroundColor=u.severity==="error"?new d.ThemeColor("statusBarItem.errorBackground"):u.severity==="warning"?new d.ThemeColor("statusBarItem.warningBackground"):void 0)},Ct=()=>{let o=B.join(b,".vscode","schemas","config"),i=new Set(["core"]);try{for(let h of ge.readdirSync(o))h.endsWith(".schema.json")&&i.add(h.slice(0,-12))}catch{}let u=new Set;for(let h of n.contributes?.views??[])u.add(h.owner);for(let h of n.contributes?.status_bar??[])u.add(h.owner);for(let h of n.contributes?.diagnostics??[])u.add(h.owner);let f=new Set([...i,...u,...H]),g=Array.from(f).sort();Ne.setNodes(g.map(h=>{let E=he(h),S=!E&&H.has(h),R=i.has(h),F=!E&&(u.has(h)||S);return{id:`mod:${h}`,label:h,description:S?"hidden":"",tooltip:R?`Click to open Config GUI for ${h}`:`${h} (UI module)`,icon:S?"eye-closed":"settings-gear",icon_color:S?"muted":"",command:R?{kind:"open_config",target_module:h}:null,action_ids:F?[S?"unhide_module":"hide_module"]:[],action_args:F?{hide_module:{module:h},unhide_module:{module:h}}:void 0}}))},cr=!1,Et=()=>{},Tt=[],Nt={latestDaemonLogUri:null,latestPerfLogUri:null},Ue=async(o,i,u)=>{U.beginSelfCall();let f=!1;try{let g=await v.callTask(o,i,u);return f=!0,g}catch(g){throw(g instanceof Error?g.message:String(g)).includes("TASK_TIMEOUT")&&(f=!0),g}finally{U.finishSelfCall(f)}},io=async()=>{if(v.getState()==="ONLINE")try{Z=await v.queryStatus()}catch{Z=null}else Z=null,U.reset();Z&&U.observeSnapshot(Z.boot_id,Z.tasks_handled)&&Et(),xe();let o=!!(z&&z.visible);if(!cr||Y&&Y.visible||o){if(cr=!0,o){let i=so.scan();Nt={latestDaemonLogUri:Ht(y,"daemon"),latestPerfLogUri:i.latestPerfLogUri},Tt=$r(Z?.profiler_summary,i.entries)}be=zt(v.getState(),Z,X,Tt,Nt,_.uriMounts,Ce),Oe()}};T=async()=>{let o=Yr(Z,Ce);o&&(await d.env.clipboard.writeText(o),d.window.setStatusBarMessage("$(check) YSCB Daemon error log copied",2500))},M=async()=>{if(!Z)return;let{rawCount:o}=Be(Z,Ce);Ce={bootId:Z.boot_id,ackCount:o},await t.workspaceState.update(rr,Ce),xe(),be=zt(v.getState(),Z,X,Tt,Nt,_.uriMounts,Ce),Oe(!0)},x.register("builtin:daemon",io,!0);let Dt=null,lr=new WeakSet,tt=()=>{for(let o of Qe)o.includeGitChanges&&x.scheduleDebounced(o.viewId)},dr=o=>{lr.has(o)||(lr.add(o),t.subscriptions.push(o.state.onDidChange(tt)))},ao=async()=>{let o=d.extensions.getExtension("vscode.git");if(o)try{let u=(o.isActive?o.exports:await o.activate())?.getAPI?.(1);if(!u)return;Dt=u;for(let f of u.repositories??[])dr(f);t.subscriptions.push(u.onDidOpenRepository(f=>{dr(f),tt()}),u.onDidCloseRepository(()=>tt())),tt()}catch{}},co=o=>o===7||o===1?{badge:"U",badgeColor:"green"}:o===6||o===2?{badge:"D",badgeColor:"red"}:o===3?{badge:"R",badgeColor:"blue"}:o>=12&&o<=16?{badge:"!",badgeColor:"red"}:{badge:"M",badgeColor:"yellow"},lo=()=>{if(!Dt)return[];let o=new Map;for(let i of Dt.repositories??[]){let u=[...i.state.mergeChanges??[],...i.state.workingTreeChanges??[],...i.state.indexChanges??[]];for(let f of u){if(!f?.uri?.fsPath)continue;let g=B.relative(b,f.uri.fsPath).replace(/\\/g,"/");if(!(!g||g.startsWith("..")||B.isAbsolute(g))&&!o.has(g)){let h=co(f.status);o.set(g,{relPosixPath:g,...h})}}}return Array.from(o.values())},uo=o=>{let i=[];for(let u of o??[])try{let f=de(u,_),g=B.relative(b,f.realPath).replace(/\\/g,"/");g&&!g.startsWith("..")&&i.push(g)}catch{}return i},po=o=>{let i=new Set(o.item_actions.map(j=>j.id)),u=o.render_mode==="dashboard",f=o.include_git_changes===!0,g=f?uo(o.git_changes_exclude_uris):[],h=null,E=null,S=null,R=!1,F=null,k=null,O=()=>{S&&R&&E&&S.webview.postMessage({type:"viewState",payload:E})};if(u){let j={resolveWebviewView(A){S=A,R=!1,A.webview.options={enableScripts:!0},A.webview.html=Qr(Ke(),o.view_id),A.webview.onDidReceiveMessage(async ee=>{if(ee?.type==="ready")R=!0,O();else if(ee?.type==="clickNode"&&typeof ee.nodeId=="string"){let D=oe.get(o.view_id)?.get(ee.nodeId);D?.command&&await et(D.command)}}),A.onDidChangeVisibility(()=>{x.setVisible(o.view_id,A.visible),A.visible&&O()}),A.onDidDispose(()=>{S===A&&(S=null,R=!1,x.setVisible(o.view_id,!1))}),!x.setVisible(o.view_id,A.visible)&&A.visible&&E===null&&x.triggerNow(o.view_id)}};t.subscriptions.push(d.window.registerWebviewViewProvider(o.view_id,j,{webviewOptions:{retainContextWhenHidden:!1}}))}else F=new vt(i),k=d.window.createTreeView(o.view_id,{treeDataProvider:F}),t.subscriptions.push(F,k),k.onDidChangeVisibility(j=>x.setVisible(o.view_id,j.visible));Qe.push({owner:o.owner,viewId:o.view_id,includeGitChanges:f,clearView:()=>{F&&k?(F.setNodes([]),k.message=void 0):(oe.delete(o.view_id),E={header_card:null,nodes:[],empty_message:"",context_map:{}},O())},resetDedup:()=>{h=null}});let J=`yscb.viewCache.${o.view_id}`,ae=async()=>{let j=null,A=!1;if(v.getState()==="ONLINE")try{let $=await Ue(o.provider_task,{},{priority:"background",allowConditional:!1}),ce=Se($);ce&&typeof ce=="object"&&!Array.isArray(ce)&&(j=ce,A=!0)}catch($){e.appendLine(`[view:${o.view_id}] ${$ instanceof Error?$.message:String($)}`)}else o.offline_snapshot_uri&&(j=Vt(o.offline_snapshot_uri,_,$=>e.appendLine(`[view:${o.view_id}] ${$}`)));if(!he(o.owner)&&H.has(o.owner))return;j||(j=t.workspaceState.get(J)??null);let Pe=j?Hr(j):[],ee=f?Ur(Pe,Gr(lo(),g)):Pe,D={header_card:j?.header_card??null,nodes:ee,empty_message:j?.empty_message??""},P=JSON.stringify(D);if(P!==h){if((A||o.offline_snapshot_uri)&&j)try{await t.workspaceState.update(J,j)}catch($){e.appendLine(`[view:${o.view_id}] cache persist failed: ${$ instanceof Error?$.message:String($)}`)}if(h=P,u){let $=Xr(D.header_card,ee);oe.set(o.view_id,$);let ce={};for(let[ze,pe]of $.entries()){let Ye=Wr(o.view_id,ze,pe,i);Ye&&(ce[ze]=Ye)}E={...D,context_map:ce},O()}else F&&k&&(F.setNodes(ee),k.message=ee.length===0&&j?.empty_message?j.empty_message:void 0)}};x.register(o.view_id,ae,u?!1:!!k?.visible);let ue=(j,A)=>{t.subscriptions.push(d.commands.registerCommand(j,async Pe=>{let ee=ne(Pe);if(A.confirm_message&&await d.window.showWarningMessage(A.confirm_message,{modal:!0},"Confirm")!=="Confirm")return;let D={...A.default_args,...ee?.action_args?.[A.id]??{}};if(A.local_command){let P=typeof D.target_uri=="string"&&D.target_uri.trim()?D.target_uri.trim():me(ee)?.uri,$=typeof D.line=="number"?D.line:ee?.command?.line;await _e(A.local_command,P,$);return}if(A.task_id){if(A.security_tier==="safe"&&!A.interactive_tty&&!A.confirm_message&&!A.run_in_terminal&&v.getState()==="ONLINE")try{let P=await Ue(A.task_id,D,{priority:"foreground",allowConditional:!1});if(P.ok!==!0){let $=P.error&&typeof P.error=="object"&&!Array.isArray(P.error)?P.error:null;throw new Error(typeof $?.message=="string"?$.message:`Action '${A.title}' failed.`)}x.triggerNow(o.view_id);for(let $ of St)$.owner===o.owner&&x.triggerNow($.providerId);for(let $ of kt)$.owner===o.owner&&x.triggerNow($.providerId);return}catch(P){d.window.showErrorMessage(P instanceof Error?P.message:String(P));return}Ze(A.task_id,dt(A.task_id,D,A))}}))};for(let j of o.header_actions)ue(`yscb.action.${o.owner}.${o.id}.hdr.${j.id}`,j);for(let j of o.item_actions)ue(`yscb.action.${o.owner}.${o.id}.item.${j.id}`,j)};for(let o of n.contributes?.views??[])po(o);for(let o of n.contributes?.status_bar??[]){let i=o.alignment==="right"?d.StatusBarAlignment.Right:d.StatusBarAlignment.Left,u=d.window.createStatusBarItem(i,o.priority);t.subscriptions.push(u),kt.push({owner:o.owner,providerId:`sb:${o.id}`,item:u}),x.register(`sb:${o.id}`,async()=>{let f=null;if(v.getState()==="ONLINE")try{let g=await Ue(o.provider_task,{},{priority:"background",allowConditional:!1}),h=Se(g);h&&typeof h=="object"&&!Array.isArray(h)&&(f=h)}catch(g){e.appendLine(`[sb:${o.id}] ${g instanceof Error?g.message:String(g)}`),f=null}else o.offline_snapshot_uri&&(f=Vt(o.offline_snapshot_uri,_,g=>e.appendLine(`[sb:${o.id}] ${g}`)));if(!he(o.owner)&&H.has(o.owner)){u.hide();return}if(!f||!f.visible){u.hide();return}u.text=f.text,u.tooltip=f.tooltip,u.backgroundColor=f.severity==="error"?new d.ThemeColor("statusBarItem.errorBackground"):f.severity==="warning"?new d.ThemeColor("statusBarItem.warningBackground"):void 0,u.command=f.command?{command:"yscb._dispatchNodeCommand",title:f.text,arguments:[f.command]}:void 0,u.show()})}for(let o of n.contributes?.diagnostics??[]){let i=d.languages.createDiagnosticCollection(`yscb.${o.id}`);t.subscriptions.push(i),St.push({owner:o.owner,providerId:`diag:${o.id}`,col:i}),x.register(`diag:${o.id}`,async()=>{if(v.getState()==="ONLINE")try{let u=await Ue(o.provider_task,{},{priority:"background",allowConditional:!1}),f=Se(u),g=qe(f,"data")??f;if(!he(o.owner)&&H.has(o.owner)){i.clear();return}if(i.clear(),!g||!Array.isArray(g.items))return;let h=new Map,E=new Map;for(let S of g.items){let R=E.get(S.file_uri);if(R===void 0){try{R=de(S.file_uri,_).realPath}catch(ue){e.appendLine(`[diag:${o.id}] Skipped invalid URI '${S.file_uri}': ${ue instanceof Error?ue.message:String(ue)}`),R=null}E.set(S.file_uri,R)}if(R===null)continue;let F=Math.max(0,(S.line??1)-1),k=Math.max(0,(S.column??1)-1),O=S.severity==="warning"?d.DiagnosticSeverity.Warning:S.severity==="info"?d.DiagnosticSeverity.Information:d.DiagnosticSeverity.Error,J=new d.Diagnostic(new d.Range(F,k,F,k+1),S.message,O);J.code=S.code;let ae=h.get(R)??[];ae.push(J),h.set(R,ae)}for(let[S,R]of h.entries())i.set(d.Uri.file(S),R)}catch(u){e.appendLine(`[diag:${o.id}] ${u instanceof Error?u.message:String(u)}`)}})}De=()=>{let o=new Set;for(let i of Qe){let u=!he(i.owner)&&H.has(i.owner);o.has(i.owner)||(o.add(i.owner),d.commands.executeCommand("setContext",`yscb.hidden.${i.owner}`,u)),x.setSuspended(i.viewId,u),u&&(i.resetDedup(),i.clearView())}for(let i of kt){let u=!he(i.owner)&&H.has(i.owner);x.setSuspended(i.providerId,u),u&&i.item.hide()}for(let i of St){let u=!he(i.owner)&&H.has(i.owner);x.setSuspended(i.providerId,u),u&&i.col.clear()}Ct()};let ur=(o,i)=>{let u=o?.action_args?.[i?"hide_module":"unhide_module"]?.module??(o?.id?.startsWith("mod:")?o.id.slice(4):void 0);if(!u||he(u))return;let f;try{f=zr(Array.from(H),u,i)}catch(h){d.window.showErrorMessage(h instanceof Error?h.message:String(h));return}H=new Set(f),De();let g=++Ge;Ie+=1,er=er.then(async()=>{g===Ge&&(await Xt({modId:"vscode-support",key:"hidden_modules",typedValue:f,local:!0,isSecret:!1,rpc:v,headless:L}),We=new Set(f))}).catch(h=>{g===Ge&&(H=new Set(We),De()),d.window.showErrorMessage(h instanceof Error?h.message:String(h))}).finally(()=>{Ie=Math.max(0,Ie-1)})},Pt=async o=>{let i=Ht(y,o);if(!i){d.window.showInformationMessage(`No .jsonl log file found yet under cache://logs/${o}/.`);return}await et({kind:"open_file",target_uri:i})},Le=null,fo=()=>{if(Le){Le.show(!1);return}let o="\x1B[36myscb>\x1B[0m ",i=new d.EventEmitter,u=new ft(y),f=new pt,g=[],h=0,E="",S=!1,R=null,F=[],k=null,O=null,J=!1,ae=()=>{i.fire(`\r\x1B[2K${o}${E}`)},ue=D=>{if(!f.isSelfPid(D.pid)&&!(!S&&D.caller_mode==="event")){if(R){F.push(D);return}i.fire(`\r\x1B[2K${Ft(D)}${o}${E}`)}},j=()=>{if(F.length===0)return;let D=F;F=[];for(let P of D)!f.isSelfPid(P.pid)&&(S||P.caller_mode!=="event")&&i.fire(Ft(P))},A=()=>{if(!J){f.prune();for(let D of u.pollNewRecords())ue(D)}},Pe=D=>{let P=D.trim();if(i.fire(`\r
`),!P){i.fire(o);return}if((g.length===0||g[g.length-1]!==P)&&(g.push(P),g.length>100&&g.shift()),h=g.length,P==="clear"||P===":clear"){i.fire(`\x1B[2J\x1B[H${o}`);return}if(P===":events"){S=!S,i.fire(`\x1B[90mBackground [EVENT] logs: ${S?"ON":"OFF"}\x1B[0m\r
${o}`);return}if(P===":help"){i.fire(["\x1B[1mYSCB Console Commands:\x1B[0m",`  <mod> <cmd> [args...]   Run any yscb command directly (e.g. 'aw plan status', 'ast grep "foo"')`,"  :events                 Toggle background [EVENT] activity lines (currently "+(S?"ON":"OFF")+")","  clear / :clear / Ctrl+L Clear screen","  Ctrl+C                  Cancel running command or clear line",""].join(`\r
`)+o);return}let $=Or(P);if($.error){i.fire(`\x1B[31m${$.error}\x1B[0m\r
${o}`);return}if($.argv.length===0){i.fire(o);return}let ce;try{ce=V()}catch(G){i.fire(`\x1B[31m${G instanceof Error?G.message:String(G)}\x1B[0m\r
${o}`);return}let ze=It(process.env,n.agent_env_prefixes??[]);ze.TERM="xterm-256color";let pe=oo.spawn(ce.executable,[...ce.launcherFlags,C,...$.argv],{cwd:w,shell:!1,windowsHide:!0,env:ze,stdio:["ignore","pipe","pipe"]});R=pe,f.trackStart(pe.pid);let Ye=new Zt.StringDecoder("utf8"),vr=new Zt.StringDecoder("utf8"),nt=G=>{!J&&G&&i.fire(G.replace(/\r?\n/g,`\r
`))};pe.stdout?.on("data",G=>nt(Ye.write(G))),pe.stderr?.on("data",G=>nt(vr.write(G)));let wr=(G,xr)=>{if(R===pe){if(f.trackExit(pe.pid),J){R=null;return}nt(Ye.end()),nt(vr.end()),xr?i.fire(`\x1B[31m${xr}\x1B[0m\r
`):G&&G!==0&&i.fire(`\x1B[90m[exit ${G}]\x1B[0m\r
`);try{A()}finally{R=null}j(),i.fire(o)}};pe.on("error",G=>wr(1,`Spawn error: ${G.message}`)),pe.on("close",G=>wr(G))},ee={onDidWrite:i.event,open:()=>{u.seedToCurrentEof();let D=B.join(y,".cache","logs","perf");k=d.workspace.createFileSystemWatcher(new d.RelativePattern(D,"*.jsonl")),k.onDidCreate(A),k.onDidChange(A),O=setInterval(A,500),i.fire(`\x1B[1mYS-Codebase Console & Live Activity Stream\x1B[0m \x1B[90m(type '<mod> <cmd>' or ':help')\x1B[0m\r
${o}`)},close:()=>{J=!0,O&&clearInterval(O),O=null,k?.dispose(),k=null,R&&(R.kill(),R=null),i.dispose(),Le=null},handleInput:D=>{if(R){D===""&&(i.fire(`^C\r
`),R.kill("SIGINT"));return}if(D==="\r"){let P=E;E="",Pe(P)}else if(D==="")E="",i.fire(`^C\r
${o}`);else if(D==="\f")i.fire(`\x1B[2J\x1B[H${o}${E}`);else if(D===""||D==="\b"){let P=Array.from(E);P.length>0&&(P.pop(),E=P.join(""),ae())}else if(D==="\x1B[A")g.length>0&&h>0&&(h-=1,E=g[h],ae());else if(D==="\x1B[B")h<g.length-1?(h+=1,E=g[h]):(h=g.length,E=""),ae();else if(!D.startsWith("\x1B")){let P=D.replace(/[\r\n\x00-\x1f\x7f]/g,"");P&&(E+=P,i.fire(P))}}};Le=d.window.createTerminal({name:"YSCB Console",pty:ee}),Le.show(!1)};t.subscriptions.push({dispose:()=>Le?.dispose()});let pr=(o,i)=>typeof o.message=="string"?o.message:typeof o.error=="string"?o.error:typeof o.error?.message=="string"?String(o.error.message):i;t.subscriptions.push(d.commands.registerCommand("yscb.startDaemon",async()=>{if(!X){X="starting",xe();try{await L.run(["--json","daemon","start"],!1),v.tryConnectFromDisk(!0)}catch(o){d.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{X=null,xe()}}}),d.commands.registerCommand("yscb.reloadDaemon",async()=>{if(!(v.getState()!=="ONLINE"||X)){X="reloading",xe();try{let o=await v.sendControl("control_reload",{modules:[]});if(o.ok===!1)throw new Error(pr(o,"Daemon reload rejected."))}catch(o){d.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{X=null,xe(),x.triggerNow("builtin:daemon")}}}),d.commands.registerCommand("yscb.stopDaemon",async()=>{if(!(v.getState()!=="ONLINE"||X)){X="stopping",xe();try{let o=await v.sendControl("control_stop",{force:!1});if(o.ok===!1)throw new Error(pr(o,"Daemon stop rejected."))}catch(o){d.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{X=null,xe()}}}),d.commands.registerCommand("yscb.refreshAll",()=>{v.tryConnectFromDisk(!0),ot()}),d.commands.registerCommand("yscb.openConfigGui",async()=>{let o=await d.window.showInputBox({prompt:"Module ID to configure",value:"core"});o&&o.trim()&&await tr(o.trim())}),d.commands.registerCommand("yscb.openConsole",fo),d.commands.registerCommand("yscb.syncWorkspace",()=>Ze("vscode.sync",["vscode","sync"])),d.commands.registerCommand("yscb.openLatestDaemonLog",()=>Pt("daemon")),d.commands.registerCommand("yscb.copyDaemonErrors",()=>T()),d.commands.registerCommand("yscb.dismissDaemonErrors",()=>M()),d.commands.registerCommand("yscb.hideModule",o=>ur(o,!0)),d.commands.registerCommand("yscb.unhideModule",o=>ur(o,!1)),d.commands.registerCommand("yscb.node.openInEditor",o=>{let i=ne(o);return _e("open_file",me(i)?.uri,i?.command?.line)}),d.commands.registerCommand("yscb.node.openPreview",o=>_e("open_preview",me(ne(o))?.uri)),d.commands.registerCommand("yscb.node.openPreviewSide",o=>_e("open_preview_side",me(ne(o))?.uri)),d.commands.registerCommand("yscb.node.revealInExplorer",o=>_e("reveal_in_explorer",me(ne(o))?.uri)),d.commands.registerCommand("yscb.node.copyRelativePath",o=>_e("copy_relative_path",me(ne(o))?.uri)),d.commands.registerCommand("yscb.node.copyPath",o=>_e("copy_path",me(ne(o))?.uri)),d.commands.registerCommand("yscb.daemonStatusBarMenu",async()=>{let o=v.getState()==="ONLINE",i=[{label:"$(dashboard) Focus Daemon & Runtime View",description:"Open YS-Codebase sidebar",action:"focus"},...o?[{label:"$(refresh) Reload Daemon",description:"Gracefully reload workspace modules",action:"reload"},{label:"$(debug-stop) Stop Daemon",description:"Shut down workspace daemon",action:"stop"}]:[{label:"$(play) Start Daemon",description:"Wake workspace daemon",action:"start"}],{label:"$(sync) Refresh All Views",description:"Re-query daemon and active views",action:"refresh"},{label:"$(output) Open Latest Daemon Log",description:"cache://logs/daemon/*.jsonl",action:"daemon_log"},{label:"$(graph-line) Open Latest Perf Trace",description:"cache://logs/perf/*.jsonl",action:"perf_log"}],u=await d.window.showQuickPick(i,{placeHolder:`YS-Codebase Daemon (${v.getState()})`});u&&(u.action==="focus"?await d.commands.executeCommand("workbench.view.extension.yscb-explorer"):u.action==="start"?await d.commands.executeCommand("yscb.startDaemon"):u.action==="reload"?await d.commands.executeCommand("yscb.reloadDaemon"):u.action==="stop"?await d.commands.executeCommand("yscb.stopDaemon"):u.action==="refresh"?await d.commands.executeCommand("yscb.refreshAll"):u.action==="daemon_log"?await Pt("daemon"):u.action==="perf_log"&&await Pt("perf"))}));let rt=d.workspace.createFileSystemWatcher(new d.RelativePattern(B.dirname(I),"daemon.json")),At=()=>v.tryConnectFromDisk();rt.onDidCreate(At),rt.onDidChange(At),rt.onDidDelete(At),t.subscriptions.push(rt);let fr=(o,i)=>{if(o.size!==i.size)return!1;for(let u of o)if(!i.has(u))return!1;return!0},Rt=d.workspace.createFileSystemWatcher(new d.RelativePattern(r,"yscb-workspace.json")),mr=()=>{N.invalidate(),xt.invalidate();let o=Re(s);if(Ie===0&&o&&Array.isArray(o.hidden_modules)){let i=new Set(o.hidden_modules.filter(u=>typeof u=="string"));We=new Set(i),fr(H,i)||(H=i,De())}m(o)};Rt.onDidCreate(mr),Rt.onDidChange(mr),t.subscriptions.push(Rt);let mo=B.join(b,".vscode","schemas","config"),Mt=d.workspace.createFileSystemWatcher(new d.RelativePattern(mo,"*.schema.json"));Mt.onDidCreate(()=>Ct()),Mt.onDidDelete(()=>Ct()),t.subscriptions.push(Mt);let hr=new Map,Ot=(o,i)=>{for(let u of i??[]){let f=hr.get(u);if(f){f.add(o);continue}f=new Set([o]),hr.set(u,f);let g=u.includes(".cache"),h=g?Nr(u,y):null,E=h?new d.RelativePattern(h.baseDir,h.pattern):new d.RelativePattern(a,u),S=d.workspace.createFileSystemWatcher(E),R=F=>{let k=B.relative(b,F.fsPath).replace(/\\/g,"/");if(!Vr(k,n.yscb_root_rel,g))for(let O of f)x.scheduleDebounced(O)};S.onDidCreate(R),S.onDidChange(R),S.onDidDelete(R),t.subscriptions.push(S)}};for(let o of n.contributes?.views??[])Ot(o.view_id,o.watch_globs);for(let o of n.contributes?.status_bar??[])Ot(`sb:${o.id}`,o.watch_globs);for(let o of n.contributes?.diagnostics??[])Ot(`diag:${o.id}`,o.watch_globs);let gr=[],br=o=>{if(o.realPath)try{let i=ge.lstatSync(o.realPath);return i.isSymbolicLink()?ht(o.uri,_):i.isFile()?`${i.mtimeMs}:${i.size}`:null}catch{return null}return ht(o.uri,_)},yr=(o,i,u)=>{if(!u)return;let f=null;try{f=de(u,_).realPath}catch{f=null}let g={owner:o,providerId:i,uri:u,realPath:f,lastStat:ht(u,_)};if(gr.push(g),!!f)try{let h=d.workspace.createFileSystemWatcher(new d.RelativePattern(B.dirname(f),B.basename(f))),E=()=>{g.lastStat=br(g),v.getState()!=="ONLINE"&&x.scheduleDebounced(i)};h.onDidCreate(E),h.onDidChange(E),h.onDidDelete(E),t.subscriptions.push(h)}catch{}};for(let o of n.contributes?.views??[])yr(o.owner,o.view_id,o.offline_snapshot_uri);for(let o of n.contributes?.status_bar??[])yr(o.owner,`sb:${o.id}`,o.offline_snapshot_uri);Et=()=>{for(let o of n.contributes?.views??[])x.triggerNow(o.view_id);for(let o of n.contributes?.status_bar??[])x.triggerNow(`sb:${o.id}`);for(let o of n.contributes?.diagnostics??[])x.triggerNow(`diag:${o.id}`)};let ot=()=>{x.triggerNow("builtin:daemon"),Et()},ho=async()=>{if(Ie>0||v.getState()!=="ONLINE")return;let o=Ge;try{let i=await Ue("core.config.get",{module:"vscode-support",key:"hidden_modules"},{priority:"background",allowConditional:!1});if(Ie>0||Ge!==o)return;let u=Se(i),f=qe(u,"data")?.value;if(Array.isArray(f)){let g=new Set(f.filter(h=>typeof h=="string"));We=new Set(g),fr(H,g)||(H=g,De())}}catch{}};v.onStateChange(()=>{let o=v.getState();if((X==="starting"&&o==="ONLINE"||X==="stopping"&&o==="SLEEPING")&&(X=null),o==="CONNECTING"){xe();return}o==="ONLINE"&&ho(),ot()}),t.subscriptions.push(d.window.onDidChangeWindowState(o=>{o.focused&&(v.tryConnectFromDisk(!1),ot())}));let go=Math.max(500,Math.min(3e4,n.status_poll_ms||2e3)),$e=0,bo=setInterval(()=>{let o=v.getState(),i=d.window.state.focused;if(o==="ONLINE"){i?($e=0,x.triggerNow("builtin:daemon")):($e+=1,$e%2===0&&x.triggerNow("builtin:daemon"));return}if(o==="SLEEPING"){if(i)$e=0;else if($e+=1,$e%3!==0)return;v.tryConnectFromDisk(!1);for(let u of gr){if(!he(u.owner)&&H.has(u.owner))continue;let f=br(u);f!==u.lastStat&&(u.lastStat=f,x.triggerNow(u.providerId))}}},go);t.subscriptions.push({dispose:()=>clearInterval(bo)}),De(),Qe.some(o=>o.includeGitChanges)&&ao(),v.tryConnectFromDisk(),ot()}function Xo(){}0&&(module.exports={activate,deactivate});
