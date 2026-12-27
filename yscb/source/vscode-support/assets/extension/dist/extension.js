"use strict";var sn=Object.create;var Ze=Object.defineProperty;var an=Object.getOwnPropertyDescriptor;var cn=Object.getOwnPropertyNames;var ln=Object.getPrototypeOf,dn=Object.prototype.hasOwnProperty;var un=(t,e)=>{for(var n in e)Ze(t,n,{get:e[n],enumerable:!0})},uo=(t,e,n,s)=>{if(e&&typeof e=="object"||typeof e=="function")for(let r of cn(e))!dn.call(t,r)&&r!==n&&Ze(t,r,{get:()=>e[r],enumerable:!(s=an(e,r))||s.enumerable});return t};var Y=(t,e,n)=>(n=t!=null?sn(ln(t)):{},uo(e||!t||!t.__esModule?Ze(n,"default",{value:t,enumerable:!0}):n,t)),pn=t=>uo(Ze({},"__esModule",{value:!0}),t);var jn={};un(jn,{activate:()=>In,deactivate:()=>Ln});module.exports=pn(jn);var Go=Y(require("node:child_process")),Ho=Y(require("node:crypto")),Ce=Y(require("node:fs")),j=Y(require("node:path")),Ut=require("node:string_decoder"),d=Y(require("vscode"));var xo=Y(require("node:crypto")),Ie=Y(require("node:fs")),ko=Y(require("node:net"));var ot=Y(require("node:child_process")),X=Y(require("node:fs")),nt=Y(require("node:path")),fn=["YSCB_CALLER_MODE","ANTIGRAVITY_AGENT","ANTIGRAVITY_CONVERSATION_ID","ANTIGRAVITY_TRAJECTORY_ID","ANTIGRAVITY_SESSION","AGY_AGENT","AGY_SESSION","CLAUDECODE","CLAUDE_CODE_ENTRYPOINT","CLAUDE_CODE_SESSION_ID","CLAUDE_CODE_SSE_PORT","CODEX_SANDBOX","CODEX_THREAD_ID","CODEX_CI","GEMINI_CLI","CURSOR_AGENT","OPENCODE","AIDER_SESSION","WINDSURF_AGENT"],mn=["CI","GITHUB_ACTIONS","GITLAB_CI","TF_BUILD","BUILDKITE","CIRCLECI","TRAVIS","JENKINS_URL","BITBUCKET_BUILD_NUMBER"],fo=new Set([...fn,...mn]);function se(t=process.platform){return t==="win32"?nt.win32:nt.posix}function _e(t,e=process.platform){let s=se(e).resolve(t);return e==="win32"?s.replace(/[.\s]+$/,"").toLowerCase():s}function be(t,e,n=process.platform){let s=se(n),r=s.relative(_e(t,n),_e(e,n));return r===""||!r.startsWith("..")&&!s.isAbsolute(r)}function po(t,e){let n=e.platform??process.platform,s=se(n),r=_e(t,n),i=s.join(e.realYscbRoot,"config.local");if(be(i,r,n))return!0;let c=_e(s.join(e.realHostDir,"yscb.config.local.json"),n);if(r===c)return!0;let l=_e(s.join(e.realYscbRoot,".cache","daemon","daemon.json"),n);if(r===l)return!0;let p=r.replace(/\\/g,"/").toLowerCase(),b=p.slice(p.lastIndexOf("/")+1);return!!(p.endsWith("/.git/config")||p===".git/config"||b===".env"||b.startsWith(".env.")||b.endsWith(".pem")||b.endsWith(".key")||b.endsWith(".p12"))}function hn(t,e,n){let s=se(n),r=[],i=s.resolve(t);for(;;)try{if(X.lstatSync(i).isSymbolicLink()){let b;try{b=X.realpathSync.native(i)}catch{throw new Error("ACCESS_DENIED: dangling symlink rejected.")}if(!e.some(g=>be(g,b,n)))throw new Error("ACCESS_DENIED: symlink target escapes allowed workspace roots.");i=b}let l=X.realpathSync.native(i);if(!e.some(b=>be(b,l,n)))throw new Error("ACCESS_DENIED: resolved path escapes allowed workspace roots.");return r.length===0?{realPath:l,exists:!0}:{realPath:s.join(l,...r.reverse()),exists:!1}}catch(c){let l=c?.code;if(l==="ENOENT"){let p=s.dirname(i);if(p===i)throw new Error("ACCESS_DENIED: unable to resolve workspace path root.");r.push(s.basename(i)),i=p;continue}throw c instanceof Error&&c.message.startsWith("ACCESS_DENIED")?c:new Error(`ACCESS_DENIED: failed to stat path (${l??"error"}).`)}}function oe(t,e,n=!1){let s=e.platform??process.platform,r=se(s);if(typeof t!="string")throw new Error("ACCESS_DENIED: URI must be a string.");let i=t.indexOf("://");if(i<=0)throw new Error(`ACCESS_DENIED: malformed SemanticUri '${t}'.`);let c=t.slice(0,i),l=t.slice(i+3);if(l.startsWith("@/")||l==="@")throw new Error(`ACCESS_DENIED: unbound module placeholder in URI '${t}'.`);if(/[\x00-\x1f\x7f]/.test(l)||l.includes("\\")||l.includes(":")||l.startsWith("/"))throw new Error(`ACCESS_DENIED: forbidden character or prefix in URI '${t}'.`);let p=l===""?[]:l.split("/");for(let R of p){if(R===""||R==="."||R==="..")throw new Error(`ACCESS_DENIED: forbidden path segment in URI '${t}'.`);if(s==="win32"&&/[.\s]$/.test(R))throw new Error(`ACCESS_DENIED: trailing dot or space in Windows URI segment '${R}'.`)}let b=Object.prototype.hasOwnProperty.call(e.uriMounts,c)?e.uriMounts[c]:void 0;if(typeof b!="string")throw new Error(`ACCESS_DENIED: URI scheme '${c}://' is not exported in uri_mounts.`);let g=[e.realProjectRoot,e.realHostDir,e.realYscbRoot],k=r.resolve(e.realProjectRoot,b),w=hn(k,g,s),N=w.realPath,M=N,_=w.exists;for(let R=0;R<p.length;R+=1){let B=p[R],v=r.join(M,B);if(!_){M=v;continue}try{if(X.lstatSync(v).isSymbolicLink()){let V=X.realpathSync.native(v);if(!be(N,V,s)||!g.some(Z=>be(Z,V,s)))throw new Error(`ACCESS_DENIED: symlink '${B}' escapes mount boundary.`);M=V}else M=s==="linux"?v:X.realpathSync.native(v)}catch(C){let V=C?.code;if(V==="ENOENT"){let Z=!1;try{X.lstatSync(v).isSymbolicLink()&&(Z=!0)}catch{Z=!1}if(Z)throw new Error(`ACCESS_DENIED: dangling symlink '${B}' rejected.`);_=!1,M=v;continue}throw C instanceof Error&&C.message.startsWith("ACCESS_DENIED")?C:new Error(`ACCESS_DENIED: path verification failed (${V??"error"}).`)}}let W=p.length>0?r.join(N,...p):N;if(!be(N,M,s)||!g.some(R=>be(R,M,s))||po(W,e)||po(M,e))throw new Error(`ACCESS_DENIED: target '${t}' violates workspace boundary or secret denylist.`);return{realPath:M,exists:_,relPath:l}}function mo(t,e){let n=t.toUpperCase();return fo.has(n)?!0:e.some(s=>s.length>0&&n.startsWith(s))}function Tt(t=process.env,e=[]){let n=e.map(r=>r.toUpperCase()).filter(Boolean),s={...t};for(let r of Object.keys(s))mo(r,n)&&delete s[r];return s}function ho(t=process.env,e={},n=[]){let s=n.map(c=>c.toUpperCase()).filter(Boolean),r={};for(let c of fo)r[c]=null;for(let c of[...Object.keys(t),...Object.keys(e)])mo(c,s)&&(r[c]=null),c.toUpperCase()==="TERM"&&c!=="TERM"&&(r[c]=null);let i=t.TERM;return r.TERM=!i||i.trim().toLowerCase()==="dumb"?"xterm-256color":i,r}var et=class{cached=null;cacheKey="";invalidate(){this.cached=null,this.cacheKey=""}resolve(e,n,s="",r=process.platform,i=gn){let c=`${r}|${e}|${n}|${s}`;if(this.cached&&this.cacheKey===c)return this.cached;let l=se(r),p=[];n&&l.isAbsolute(n)&&p.push({executable:n,launcherFlags:[]});let b=r==="win32"?l.join(e,".venv","Scripts","python.exe"):l.join(e,".venv","bin","python");p.push({executable:b,launcherFlags:[]}),s&&s.trim()&&p.push({executable:s.trim(),launcherFlags:[]}),r==="win32"?(p.push({executable:"python.exe",launcherFlags:[]}),p.push({executable:"py.exe",launcherFlags:["-3"]})):(p.push({executable:"python3",launcherFlags:[]}),p.push({executable:"python",launcherFlags:[]}));for(let g of p)if(i(g.executable,g.launcherFlags))return this.cached=g,this.cacheKey=c,g;throw new Error("No executable Python 3.11+ interpreter found for current OS/container.")}};function gn(t,e){try{return ot.execFileSync(t,[...e,"-c","import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"],{shell:!1,windowsHide:!0,timeout:1500,stdio:"ignore"}),!0}catch{return!1}}function rt(t,e={},n){let s;if(Array.isArray(n?.cli_command_path)&&n.cli_command_path.length>0)s=n.cli_command_path.map(i=>String(i));else{let i=t.split(".").filter(Boolean);s=i[0]==="core"&&i.length>1?i.slice(1):i}let r=new Set;if(Array.isArray(n?.cli_positional_fields)){for(let i of n.cli_positional_fields)if(Object.prototype.hasOwnProperty.call(e,i)){let c=e[i];if(Array.isArray(c)){for(let l of c)l!=null&&s.push(typeof l=="string"?l:JSON.stringify(l));r.add(i)}else c!=null&&(s.push(typeof c=="string"?c:JSON.stringify(c)),r.add(i))}}for(let[i,c]of Object.entries(e)){if(r.has(i))continue;let l=`--${i.replace(/_/g,"-")}`;typeof c=="boolean"?c&&s.push(l):c!=null&&s.push(l,typeof c=="string"?c:JSON.stringify(c))}return s}function bn(t,e=!1){if(e)throw new Error("SECURITY_BLOCKED: secret values are strictly forbidden in CLI argv.");for(let n of t)if(typeof n!="string"||n.includes("\0"))throw new Error("SECURITY_BLOCKED: CLI argument contains forbidden NUL byte.")}async function go(t){bn(t.argv,t.isSecret===!0);let e=[...t.launcherFlags,t.realYscbEntryPath,...t.argv];return new Promise((n,s)=>{ot.execFile(t.pythonExe,e,{cwd:t.realHostDir,shell:!1,windowsHide:!0,env:Tt(process.env,t.agentEnvPrefixes),timeout:t.timeoutMs??15e3,maxBuffer:4*1024*1024},(r,i,c)=>{if(r){let l=new Error(`Headless yscb invocation failed (code=${String(r.code??"err")}).`);s(l);return}n({stdout:String(i),stderr:String(c)})})})}var yn=/^[a-z][a-z0-9_-]{0,63}$/,tt=class{constructor(e,n=process.platform){this.platform=n;this.modulesRoot=se(n).join(e,".modules")}modulesRoot;cache=new Map;invalidate(){this.cache.clear()}lookup(e){let n=e.indexOf(".");if(n<=0)return;let s=e.slice(0,n);return yn.test(s)?this.loadModuleTasks(s)?.get(e):void 0}loadModuleTasks(e){let s=se(this.platform).join(this.modulesRoot,e,"tasks.index.json");try{let r=X.lstatSync(s);if(!r.isFile()||r.isSymbolicLink())return null;let i=X.realpathSync.native(this.modulesRoot),c=X.realpathSync.native(s);if(!be(i,c,this.platform))return null;let l=this.cache.get(e);if(l&&l.mtimeMs===r.mtimeMs&&l.size===r.size)return l.tasks;let p=JSON.parse(X.readFileSync(c,"utf8")),b=Array.isArray(p?.tasks)?p.tasks:[],g=new Map;for(let k of b){if(!k||typeof k!="object"||Array.isArray(k))continue;let w=k,N=typeof w.task_id=="string"?w.task_id:"";if(!N)continue;let M={};if(Array.isArray(w.command_path)&&w.command_path.length>0&&w.command_path.every(_=>typeof _=="string"&&_.length>0)&&(M.cli_command_path=e==="core"?[...w.command_path]:[e,...w.command_path]),Array.isArray(w.args)){let _=[];for(let W of w.args)if(W&&typeof W=="object"&&!Array.isArray(W)){let R=W.field;typeof R=="string"&&R.length>0&&_.push(R)}_.length>0&&(M.cli_positional_fields=_)}g.set(N,M)}return this.cache.set(e,{mtimeMs:r.mtimeMs,size:r.size,tasks:g}),g}catch{return null}}};function bo(t,e,n=process.platform){let s=t.replace(/\\/g,"/"),r=/(?:^|\/)\.cache\/(.+)$/.exec(s);if(!r)return null;let i=r[1].split("/");if(i.length===0)return null;for(let b of i)if(!b||b==="."||b===".."||b.includes(":")||/[\x00-\x1f\x7f]/.test(b))return null;let c=se(n),l=c.join(e,".cache"),p=0;for(;p<i.length-1&&!/[*?[\]{}]/.test(i[p]);)p+=1;if(p>0){let b=c.join(l,...i.slice(0,p));if(!be(l,b,n))return null;try{let g=X.lstatSync(b);if(g.isDirectory()&&!g.isSymbolicLink())return{baseDir:b,pattern:i.slice(p).join("/")}}catch{}}return{baseDir:l,pattern:i.join("/")}}var yo=2,At=64*1024*1024,vn=2e3,vo=[250,600,1200];function Dt(t){let e={kind:t.kind,stream_id:t.stream_id,payload:t.payload};t.meta&&Object.keys(t.meta).length>0&&(e.meta=t.meta);let n=Buffer.from(JSON.stringify(e),"utf8");if(n.length>At)throw new Error(`RPC frame exceeds ${At} bytes.`);let s=Buffer.allocUnsafe(4);return s.writeUInt32BE(n.length,0),Buffer.concat([s,n])}function wn(t,e,n=process.platform){let s=se(n);if(typeof t!="string"||!s.isAbsolute(t))return!1;try{let r=Ie.realpathSync.native(t);return _e(r,n)===_e(e,n)}catch{return!1}}function wo(t,e,n=process.platform){try{let s=Ie.readFileSync(t,"utf8"),r=JSON.parse(s);return typeof r.pid!="number"||typeof r.host!="string"||typeof r.port!="number"||typeof r.boot_id!="string"||typeof r.auth_token!="string"||typeof r.workspace_root!="string"||!wn(r.workspace_root,e,n)?null:r}catch{return null}}var st=class{constructor(e,n,s,r=()=>{},i=process.platform){this.endpointPath=e;this.realYscbRoot=n;this.realHostDir=s;this.logFn=r;this.platform=i}state="SLEEPING";connectionEpoch=0;socket=null;currentBootId=null;currentPort=null;staleBootId=null;staleEndpointMtimeMs=null;bootRetryBootId=null;bootRetryCount=0;retryTimer=null;nextStreamId=1;recvBuffer=Buffer.alloc(0);pendingControls=new Map;pendingCalls=new Map;onlineWaiters=[];stateListeners=[];getState(){return this.state}getEpoch(){return this.connectionEpoch}onStateChange(e){return this.stateListeners.push(e),()=>{this.stateListeners=this.stateListeners.filter(n=>n!==e)}}setState(e){if(this.state!==e){if(this.state=e,e==="ONLINE"){let n=this.onlineWaiters.splice(0);for(let s of n)clearTimeout(s.timer),s.resolve()}for(let n of this.stateListeners)try{n(e)}catch{}}}rejectAllPending(e){for(let[n,s]of this.pendingControls.entries())clearTimeout(s.timer),this.pendingControls.delete(n),s.reject(new Error(e));for(let[n,s]of this.pendingCalls.entries())clearTimeout(s.timer),this.pendingCalls.delete(n),s.reject(new Error(`${e} (task=${s.taskId}, stream=${n})`));if(this.state==="STOPPING"){let n=this.onlineWaiters.splice(0);for(let s of n)clearTimeout(s.timer),s.reject(new Error(e))}}allocateStreamId(){let e=0;for(;this.pendingCalls.has(this.nextStreamId)||this.nextStreamId>2147483645;)if(this.nextStreamId=this.nextStreamId>=2147483645?1:this.nextStreamId+2,e+=1,e>1e5)throw new Error("RPC stream_id space exhausted.");let n=this.nextStreamId;return this.nextStreamId=n>=2147483645?1:n+2,n}clearRetryTimer(){this.retryTimer!==null&&(clearTimeout(this.retryTimer),this.retryTimer=null)}readEndpointMtimeMs(){try{return Ie.statSync(this.endpointPath).mtimeMs}catch{return null}}tryConnectFromDisk(e=!1){if(this.state==="STOPPING")return;e&&(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0);let n=wo(this.endpointPath,this.realYscbRoot,this.platform);if(!n){if(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.state==="SLEEPING")return;this.disconnectToSleeping("DAEMON_GONE");return}if(!e&&this.staleBootId!==null&&n.boot_id===this.staleBootId){let s=this.readEndpointMtimeMs();if(s===null||s===this.staleEndpointMtimeMs)return;this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0}(this.state==="ONLINE"||this.state==="CONNECTING")&&this.currentBootId===n.boot_id||(this.bootRetryBootId!==n.boot_id&&(this.bootRetryBootId=n.boot_id,this.bootRetryCount=0),this.connectEndpoint(n))}connectEndpoint(e){let n=this.currentBootId;this.connectionEpoch+=1;let s=this.connectionEpoch;if(this.socket){let l=this.socket;this.socket=null,l.removeAllListeners(),l.destroy()}this.recvBuffer=Buffer.alloc(0),n!==null&&n!==e.boot_id?this.rejectAllPending("DAEMON_RESTARTED"):this.rejectAllPending("RPC_RECONNECTING"),this.currentBootId=e.boot_id,this.currentPort=e.port,this.staleBootId=null,this.setState("CONNECTING");let r=ko.createConnection({host:e.host,port:e.port});r.setNoDelay(!0),this.socket=r;let i=setTimeout(()=>{s!==this.connectionEpoch||this.state!=="CONNECTING"||(this.logFn(`RPC handshake timeout (boot=${e.boot_id.slice(0,8)}).`),this.staleBootId=e.boot_id,this.disconnectToSleeping("HANDSHAKE_TIMEOUT"))},vn),c=l=>{if(clearTimeout(i),s!==this.connectionEpoch)return;let p=this.currentBootId,b=this.currentPort;this.socket===r&&(this.socket=null),r.removeAllListeners(),r.destroy(),this.recvBuffer=Buffer.alloc(0),this.rejectAllPending(l);let g=this.state==="CONNECTING",k=wo(this.endpointPath,this.realYscbRoot,this.platform);if(!k){this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.currentBootId=null,this.currentPort=null,this.setState("SLEEPING");return}if(k.boot_id===p&&k.port===b){if(this.currentBootId=null,this.currentPort=null,g&&l==="RPC_TRANSPORT_ERROR"&&p!==null&&this.bootRetryCount<vo.length){let w=vo[this.bootRetryCount];this.bootRetryBootId=p,this.bootRetryCount+=1,this.setState("SLEEPING"),this.clearRetryTimer(),this.retryTimer=setTimeout(()=>{this.retryTimer=null,this.state==="SLEEPING"&&this.tryConnectFromDisk(!1)},w);return}this.staleBootId=p,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.setState("SLEEPING");return}this.bootRetryBootId=k.boot_id,this.bootRetryCount=0,this.connectEndpoint(k)};r.on("connect",()=>{if(s!==this.connectionEpoch)return;let l=Dt({kind:"hello",stream_id:0,payload:{protocol:yo,auth_token:e.auth_token,boot_id:e.boot_id,workspace_root:this.realYscbRoot}});r.write(l)}),r.on("data",l=>{s===this.connectionEpoch&&(this.recvBuffer=this.recvBuffer.length===0?l:Buffer.concat([this.recvBuffer,l]),this.drainFrames(s,e.boot_id,i))}),r.on("error",()=>c("RPC_TRANSPORT_ERROR")),r.on("close",()=>c("RPC_TRANSPORT_CLOSED"))}drainFrames(e,n,s){for(;this.recvBuffer.length>=4;){let r=this.recvBuffer.readUInt32BE(0);if(r>At){this.disconnectToSleeping("FRAME_TOO_LARGE");return}if(this.recvBuffer.length<4+r)return;let i=this.recvBuffer.subarray(4,4+r).toString("utf8");this.recvBuffer=this.recvBuffer.length===4+r?Buffer.alloc(0):this.recvBuffer.subarray(4+r);let c;try{c=JSON.parse(i)}catch{this.disconnectToSleeping("FRAME_JSON_INVALID");return}if(e!==this.connectionEpoch)return;this.handleInboundFrame(c,n,s)}}handleInboundFrame(e,n,s){if(e.kind==="hello_ack"&&e.stream_id===0){clearTimeout(s),e.payload?.ok===!0&&e.payload?.protocol===yo&&e.payload?.boot_id===n?(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.setState("ONLINE")):(this.staleBootId=n,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.disconnectToSleeping("HELLO_REJECTED"));return}if(e.kind==="control_ack"&&e.stream_id===0){let r=typeof e.meta?.req_id=="string"?e.meta.req_id:"",i=this.pendingControls.get(r);i&&(clearTimeout(i.timer),this.pendingControls.delete(r),i.resolve(e.payload??{}));return}if(e.kind==="call_result"&&e.stream_id>0){let r=this.pendingCalls.get(e.stream_id);if(r){clearTimeout(r.timer),this.pendingCalls.delete(e.stream_id);let i=e.payload&&typeof e.payload=="object"?e.payload:{},c=typeof e.meta?.error_code=="string"?e.meta.error_code:"",l=typeof e.meta?.error_message=="string"?e.meta.error_message:"";i.ok!==!0&&!i.error&&(c||l)?r.resolve({...i,ok:!1,error:{code:c||"RPC_ERROR",message:l||"Daemon task rejected."}}):r.resolve(i)}}}disconnectToSleeping(e){if(this.clearRetryTimer(),this.connectionEpoch+=1,this.socket){let n=this.socket;this.socket=null,n.removeAllListeners(),n.destroy()}this.recvBuffer=Buffer.alloc(0),this.currentBootId=null,this.currentPort=null,this.rejectAllPending(e),this.state!=="STOPPING"&&this.setState("SLEEPING")}waitForOnline(e=1e4){return this.state==="ONLINE"?Promise.resolve():this.state==="STOPPING"?Promise.reject(new Error("EXTENSION_DISPOSED")):new Promise((n,s)=>{let r={resolve:n,reject:s,timer:setTimeout(()=>{this.onlineWaiters=this.onlineWaiters.filter(i=>i!==r),s(new Error(`Timed out waiting ${e}ms for daemon HELLO_ACK.`))},e)};this.onlineWaiters.push(r),this.tryConnectFromDisk(!0)})}sendControl(e,n,s=5e3){if(this.state!=="ONLINE"||!this.socket)return Promise.reject(new Error("RPC_NOT_ONLINE"));let r=xo.randomBytes(12).toString("hex"),i=Dt({kind:e,stream_id:0,payload:n,meta:{req_id:r}});return new Promise((c,l)=>{let p=setTimeout(()=>{this.pendingControls.delete(r),l(new Error(`Control frame '${e}' timed out after ${s}ms.`))},s);this.pendingControls.set(r,{resolve:c,reject:l,timer:p}),this.socket.write(i)})}async queryStatus(e=3e3){let n=await this.sendControl("control_status",{},e);return n.ok===!0&&n.status&&typeof n.status=="object"?n.status:null}callTask(e,n,s={}){if(this.state!=="ONLINE"||!this.socket)return Promise.reject(new Error(`RPC_NOT_ONLINE (task=${e})`));let r=s.priority??"background",i=s.allowConditional??!1,c=s.timeoutMs??15e3,l=this.allocateStreamId(),p={task_id:e,raw_input:n,workspace_root:this.realYscbRoot,caller_cwd:this.realHostDir,caller_env:{},caller_surface:"sdk",priority:r,approval_scope:[],allow_conditional:i,timeout_ms:c,propagation:{},client_owns_flight_logs:!1,include_presentation:!1},b=Dt({kind:"call_start",stream_id:l,payload:p});return new Promise((g,k)=>{let w=setTimeout(()=>{this.pendingCalls.delete(l),this.logFn(`RPC timeout (task=${e}, stream=${l}, code=TASK_TIMEOUT).`),k(new Error(`RPC timeout (task=${e}, stream=${l}, code=TASK_TIMEOUT).`))},c);this.pendingCalls.set(l,{taskId:e,resolve:g,reject:k,timer:w}),this.socket.write(b)})}dispose(){this.setState("STOPPING"),this.disconnectToSleeping("EXTENSION_DISPOSED")}};function ye(t){if(t.ok!==!0){let e=t.error,n=typeof e?.code=="string"?e.code:"RPC_ERROR",s=typeof e?.message=="string"?e.message:"Daemon task failed.";throw new Error(`[${n}] ${s}`)}return t.raw_value}var de=Y(require("node:fs")),Mt=Y(require("node:path")),Rt=2*1024*1024,xn=3e4;function _o(t){if(t.includes("\0"))return{argv:[],error:"Command contains forbidden NUL byte."};let e=[],n="",s=!1,r=null,i=!1;for(let c=0;c<t.length;c+=1){let l=t[c];if(i){n+=l,s=!0,i=!1;continue}if(r==="'"){l==="'"?r=null:n+=l;continue}if(r==='"'){l==='"'?r=null:l==="\\"&&c+1<t.length&&(t[c+1]==='"'||t[c+1]==="\\")?i=!0:n+=l;continue}if(l==="'"||l==='"'){r=l,s=!0;continue}if(l==="\\"&&c+1<t.length&&(t[c+1]===" "||t[c+1]==="'"||t[c+1]==='"')){i=!0,s=!0;continue}if(/\s/.test(l)){s&&(e.push(n),n="",s=!1);continue}n+=l,s=!0}return i&&(n+="\\",s=!0),r!==null?{argv:[],error:`Unclosed ${r} quote in command.`}:(s&&e.push(n),e.length>0&&e[0].toLowerCase()==="yscb"&&e.shift(),{argv:e})}function kn(t){let e=t.trim();if(!e)return null;try{let n=JSON.parse(e);if(!n||typeof n!="object"||Array.isArray(n))return null;let s=typeof n.task_id=="string"?n.task_id:"";if(!s)return null;let r=Array.isArray(n.args)?n.args.filter(i=>typeof i=="string"):[];return{ts_utc:typeof n.ts_utc=="string"?n.ts_utc:"",epoch_ms:typeof n.epoch_ms=="number"&&Number.isFinite(n.epoch_ms)?n.epoch_ms:0,trace_id:typeof n.trace_id=="string"?n.trace_id:"",pid:typeof n.pid=="number"&&Number.isFinite(n.pid)?n.pid:-1,task_id:s,args:r,caller_mode:typeof n.caller_mode=="string"?n.caller_mode.toLowerCase():"unknown",executed_hot:n.executed_hot===!0,exit_code:typeof n.exit_code=="number"&&Number.isFinite(n.exit_code)?n.exit_code:0,ok:n.ok!==!1,error_code:typeof n.error_code=="string"?n.error_code:"",duration_ms:typeof n.duration_ms=="number"&&Number.isFinite(n.duration_ms)?n.duration_ms:0}}catch{return null}}function _n(t){return t===""?'""':/[\s"']/.test(t)?`"${t.replace(/\\/g,"\\\\").replace(/"/g,'\\"')}"`:t}function Sn(t){let e=/T(\d{2}:\d{2}:\d{2})/.exec(t);return e?e[1]:new Date().toISOString().slice(11,19)}function Ot(t){let e=Sn(t.ts_utc),n=t.caller_mode.toUpperCase(),r=`[${n==="SDK"?" SDK ":n.padEnd(5)}]`,i;t.caller_mode==="agent"?i=`\x1B[36m${r}\x1B[0m`:t.caller_mode==="human"?i=`\x1B[32m${r}\x1B[0m`:t.caller_mode==="event"?i=`\x1B[35m${r}\x1B[0m`:i=`\x1B[33m${r}\x1B[0m`;let c=t.executed_hot?"\x1B[90m[HOT]\x1B[0m ":"\x1B[90m[COLD]\x1B[0m",l=t.ok?"\x1B[32m✓\x1B[0m":"\x1B[31m✗\x1B[0m",p=t.args.length>0?t.args.map(_n).join(" "):t.task_id,b=`\x1B[90m(${Math.round(t.duration_ms)}ms)\x1B[0m`,g=t.ok?"":` \x1B[31m[${t.error_code||`exit=${t.exit_code}`}]\x1B[0m`;return`\x1B[90m${e}\x1B[0m ${i} ${c} ${l} ${p} ${b}${g}\r
`}var it=class{active=new Set;recent=new Map;trackStart(e){typeof e=="number"&&e>0&&this.active.add(e)}trackExit(e,n=Date.now()){typeof e=="number"&&e>0&&(this.active.delete(e),this.recent.set(e,n+xn))}isSelfPid(e,n=Date.now()){if(e<=0)return!1;if(this.active.has(e))return!0;let s=this.recent.get(e);return s===void 0?!1:s>=n?!0:(this.recent.delete(e),!1)}prune(e=Date.now()){for(let[n,s]of this.recent.entries())s<e&&this.recent.delete(n)}},at=class{perfDir;offsets=new Map;remainders=new Map;constructor(e){this.perfDir=Mt.join(e,".cache","logs","perf")}listRegularJsonlFiles(){let e;try{e=de.readdirSync(this.perfDir).filter(s=>s.endsWith(".jsonl")).sort()}catch{return[]}let n=[];for(let s of e){let r=Mt.join(this.perfDir,s);try{let i=de.lstatSync(r);if(i.isSymbolicLink()||!i.isFile())continue;n.push({name:s,fullPath:r,size:i.size})}catch{continue}}return n}seedToCurrentEof(){this.offsets.clear(),this.remainders.clear();for(let e of this.listRegularJsonlFiles())this.offsets.set(e.name,e.size)}pollNewRecords(){let e=this.listRegularJsonlFiles(),n=new Set,s=[];for(let r of e){n.add(r.name);let i=this.offsets.get(r.name);if((i===void 0||r.size<i)&&(i=0,this.remainders.delete(r.name)),r.size<=i){this.offsets.set(r.name,r.size);continue}let c=i,l=r.size-c;l>Rt&&(c=r.size-Rt,l=Rt,this.remainders.delete(r.name));let p,b=null;try{b=de.openSync(r.fullPath,"r"),p=Buffer.allocUnsafe(l);let M=de.readSync(b,p,0,l,c);p=p.subarray(0,M),this.offsets.set(r.name,c+M)}catch{continue}finally{if(b!==null)try{de.closeSync(b)}catch{}}let g=this.remainders.get(r.name),k=g&&g.length>0?Buffer.concat([g,p]):p,w=0,N=k.indexOf(10,w);for(;N!==-1;){let M=k.subarray(w,N).toString("utf8"),_=kn(M);_&&s.push(_),w=N+1,N=k.indexOf(10,w)}w<k.length?this.remainders.set(r.name,Buffer.from(k.subarray(w))):this.remainders.delete(r.name)}for(let r of Array.from(this.offsets.keys()))n.has(r)||(this.offsets.delete(r),this.remainders.delete(r));return s}};var U=Y(require("node:fs")),Ae=Y(require("node:path"));function Cn(t,e=0,n=65536){let s=null;try{s=U.openSync(t,"r");let r=U.fstatSync(s),i=e;r.size<i&&(i=0);let c=r.size-i;if(c<=0)return{entries:[],nextOffset:i};let l=i,p=c;c>n&&(l=r.size-n,p=n);let b=Buffer.allocUnsafe(p),g=U.readSync(s,b,0,p,l),k=b.subarray(0,g),w=l+g,N=k;if(l>0){let W=k.indexOf(10);if(W===-1)return{entries:[],nextOffset:w};N=k.subarray(W+1)}let M=N.toString("utf8"),_=[];for(let W of M.split(/\r?\n/)){let R=W.trim();if(R)try{let B=JSON.parse(R);B&&typeof B=="object"&&!Array.isArray(B)&&_.push(B)}catch{}}return{entries:_,nextOffset:w}}catch{return{entries:[],nextOffset:e}}finally{if(s!==null)try{U.closeSync(s)}catch{}}}function Re(t){let e=null;try{e=U.openSync(t,"r");let n=U.readFileSync(e,"utf8");return JSON.parse(n)}catch{return null}finally{if(e!==null)try{U.closeSync(e)}catch{}}}function $t(t,e,n){try{let s=oe(t,e,!1);return s.exists?Re(s.realPath):null}catch(s){return n?.(s),null}}function lt(t,e){try{let n=oe(t,e,!1);if(!n.exists)return null;let s=U.lstatSync(n.realPath);return!s.isFile()||s.isSymbolicLink()?null:`${s.mtimeMs}:${s.size}`}catch{return null}}function So(t,e,n){if(!/^[a-z][a-z0-9_-]{0,63}$/.test(n))throw new Error(`Invalid module ID: '${n}'`);let s=Ae.join(t,".vscode","schemas","config",`${n}.schema.json`),r=Ae.join(e,"config",n,"config.project.json"),i=Re(s),c=Re(r)??{};return{schema:i,projectLayer:c}}function Co(t,e){let n=new Map,s=t?.by_task;if(s&&typeof s=="object"&&!Array.isArray(s))for(let[i,c]of Object.entries(s)){if(!c||typeof c!="object"||Array.isArray(c))continue;let l=c,p=typeof l.avg_ms=="number"?l.avg_ms:typeof l.max_ms=="number"?l.max_ms:0,b=typeof l.count=="number"?l.count:void 0,g=`online:${i}`;n.set(g,{turn_id:g,task_id:i,duration_ms:p,source:"online",count:b})}let r=t?.recent_turns??t?.turns;if(Array.isArray(r))for(let i of r){if(!i||typeof i!="object"||Array.isArray(i))continue;let c=i,l=typeof c.trace_id=="string"?c.trace_id:typeof c.turn_id=="string"?c.turn_id:"",p=typeof c.task_id=="string"?c.task_id:"unknown",b=typeof c.duration_ms=="number"?c.duration_ms:0;l&&n.set(l,{turn_id:l,task_id:p,duration_ms:b,source:"online"})}for(let i=e.length-1;i>=0;i-=1){let c=e[i],l=typeof c.trace_id=="string"?c.trace_id:typeof c.turn_id=="string"?c.turn_id:"";if(!l||n.has(l))continue;let p=typeof c.task_id=="string"?c.task_id:"unknown",b=typeof c.duration_ms=="number"?c.duration_ms:0,g=typeof c._source_uri=="string"?c._source_uri:void 0;n.set(l,{turn_id:l,task_id:p,duration_ms:b,source:"disk",source_uri:g})}return Array.from(n.values())}function It(t,e){let n=Ae.join(t,".cache","logs",e);try{let s=U.readdirSync(n).filter(c=>c.endsWith(".jsonl")),r=null,i=-1;for(let c of s)try{let l=U.lstatSync(Ae.join(n,c));if(!l.isFile()||l.isSymbolicLink())continue;(l.mtimeMs>i||l.mtimeMs===i&&(r===null||c>r))&&(i=l.mtimeMs,r=c)}catch{}return r?`cache://logs/${e}/${r}`:null}catch{return null}}var ct=class{perfDir;fileCache=new Map;constructor(e){this.perfDir=Ae.join(e,".cache","logs","perf")}scan(){let e;try{e=U.readdirSync(this.perfDir).filter(p=>p.endsWith(".jsonl")).sort()}catch{return this.fileCache.clear(),{latestPerfLogUri:null,entries:[]}}let n=null,s=-1,r=[];for(let p of e){let b=Ae.join(this.perfDir,p);try{let g=U.lstatSync(b);if(!g.isFile()||g.isSymbolicLink())continue;r.push({name:p,fullPath:b,mtimeMs:g.mtimeMs,size:g.size}),(g.mtimeMs>s||g.mtimeMs===s&&(n===null||p>n))&&(s=g.mtimeMs,n=p)}catch{continue}}let i=r.slice(-3),c=new Set(i.map(p=>p.name));for(let p of Array.from(this.fileCache.keys()))c.has(p)||this.fileCache.delete(p);let l=[];for(let p of i){let b=this.fileCache.get(p.name);if(b&&b.mtimeMs===p.mtimeMs&&b.size===p.size){for(let N of b.entries)l.push(N);continue}let g=Cn(p.fullPath,0,65536),k=`cache://logs/perf/${p.name}`,w=g.entries.map(N=>({...N,_source_uri:k}));this.fileCache.set(p.name,{mtimeMs:p.mtimeMs,size:p.size,entries:w});for(let N of w)l.push(N)}return{latestPerfLogUri:n?`cache://logs/perf/${n}`:null,entries:l}}};function We(t,e){if(!t||typeof t!="object"||Array.isArray(t))return null;let n=t[e];return n&&typeof n=="object"&&!Array.isArray(n)?n:null}var En=4,Nn=350,Pn=12,Eo=1e3,No=/^[a-z][a-z0-9_-]{0,63}$/,Tn=new Set(["core","vscode-support"]),Dn=new Set([".git","node_modules",".venv","__pycache__"]);function To(t,e,n=!1){let s=t.replace(/\\/g,"/").replace(/^\/+/,""),r=s.split("/");for(let i of r)if(Dn.has(i))return!0;if(!n){let i=e.replace(/\\/g,"/").replace(/^\.\//,"").replace(/\/+$/,""),c=i&&i!=="."?`${i}/.cache/`:".cache/";if(s.startsWith(c)||s.includes("/.cache/"))return!0}return!1}var dt=class{constructor(e=Nn,n=En){this.debounceMs=e;this.maxConcurrent=n}timers=new Map;inFlight=new Set;dirty=new Set;visible=new Map;stale=new Set;suspended=new Set;runners=new Map;waitQueue=[];activeCount=0;disposed=!1;register(e,n,s=!0){this.runners.set(e,n),this.visible.set(e,s)}setVisible(e,n){this.visible.set(e,n),n&&this.stale.has(e)&&!this.suspended.has(e)&&(this.stale.delete(e),this.triggerNow(e))}setSuspended(e,n){if(n){this.suspended.add(e);let r=this.timers.get(e);r&&(clearTimeout(r),this.timers.delete(e)),this.dirty.delete(e),this.stale.delete(e);return}this.suspended.delete(e)&&(this.visible.get(e)===!1?this.stale.add(e):this.triggerNow(e))}scheduleDebounced(e){if(this.disposed||this.suspended.has(e))return;if(this.visible.get(e)===!1){this.stale.add(e);return}let n=this.timers.get(e);n&&clearTimeout(n);let s=setTimeout(()=>{this.timers.delete(e),this.triggerNow(e)},this.debounceMs);this.timers.set(e,s)}triggerNow(e){if(!(this.disposed||this.suspended.has(e))){if(this.visible.get(e)===!1){this.stale.add(e);return}if(this.inFlight.has(e)){this.dirty.add(e);return}this.executeSingleFlight(e)}}acquireSlot(){return this.activeCount<this.maxConcurrent?(this.activeCount+=1,Promise.resolve()):new Promise(e=>{this.waitQueue.push(()=>{this.activeCount+=1,e()})})}releaseSlot(){this.activeCount=Math.max(0,this.activeCount-1);let e=this.waitQueue.shift();e&&e()}async executeSingleFlight(e){let n=this.runners.get(e);if(n){this.inFlight.add(e);try{await this.acquireSlot();try{this.disposed||await n()}catch{}finally{this.releaseSlot()}}finally{this.inFlight.delete(e),!this.disposed&&!this.suspended.has(e)&&this.dirty.has(e)&&(this.dirty.delete(e),this.visible.get(e)!==!1?this.executeSingleFlight(e):this.stale.add(e))}}}dispose(){this.disposed=!0;for(let e of this.timers.values())clearTimeout(e);this.timers.clear(),this.dirty.clear(),this.stale.clear()}};function Do(t){let e=0;function n(s,r){if(r>Pn||e>=Eo)return[];let i=[];for(let c of s){if(e>=Eo)break;e+=1;let l=Array.isArray(c.children)?n(c.children,r+1):[];i.push({...c,children:l})}return i}return n(Array.isArray(t.nodes)?t.nodes:[],1)}function ue(t){if(!t||typeof t!="object")return null;let e=typeof t.resource_uri=="string"&&t.resource_uri.trim()?t.resource_uri.trim():null,n=t.command?.kind==="open_file"&&typeof t.command.target_uri=="string"&&t.command.target_uri.trim()?t.command.target_uri.trim():null,s=e??n;if(!s)return null;let r=t.resource_kind==="dir"?"dir":"file",i=r==="file"&&s.toLowerCase().endsWith(".md");return{uri:s,kind:r,isMarkdown:i}}function Ao(t,e){let n=[],s=ue(t);if(s&&(n.push("res:any",s.kind==="dir"?"res:dir":"res:file"),s.isMarkdown&&n.push("res:md")),Array.isArray(t.action_ids)&&t.action_ids.length>0)for(let r of t.action_ids)e.has(r)&&n.push(`act:${r}`);return n.length>0?`yscbNode ${n.join(" ")}`:void 0}function Ro(t,e,n,s){let r=ue(n),i=Array.isArray(n.action_ids)?n.action_ids.filter(l=>s.has(l)):[];if(!r&&i.length===0)return null;let c={webviewSection:"yscbNode",preventDefaultContextMenuItems:!0,yscbViewId:t,yscbNodeId:e};r&&(c.yscbResAny=!0,r.kind==="dir"?c.yscbResDir=!0:(c.yscbResFile=!0,r.isMarkdown&&(c.yscbResMd=!0)));for(let l of i)c[`yscbAct_${l}`]=!0;return c}var ut=class{lastBootId=null;lastTasksHandled=null;selfBudget=0;recordSelfDispatch(){this.selfBudget+=1}reset(){this.lastBootId=null,this.lastTasksHandled=null,this.selfBudget=0}observeSnapshot(e,n){if(this.lastBootId===null||this.lastTasksHandled===null)return this.lastBootId=e,this.lastTasksHandled=n,!1;if(e!==this.lastBootId)return this.lastBootId=e,this.lastTasksHandled=n,this.selfBudget=0,!0;let s=Math.max(0,n-this.lastTasksHandled);if(this.lastTasksHandled=n,s===0)return!1;let r=Math.min(s,this.selfBudget);return this.selfBudget-=r,s-r>0}};function An(t,e){let n=t.replace(/\\/g,"/").replace(/^\/+/,"");for(let s of e){let r=s.replace(/\\/g,"/").replace(/^\/+/,"").replace(/\/+$/,"");if(!(!r||r===".")&&(n===r||n.startsWith(`${r}/`)))return!0}return!1}function Mo(t,e){let n=t.filter(r=>r.relPosixPath&&!An(r.relPosixPath,e)).sort((r,i)=>r.relPosixPath.localeCompare(i.relPosixPath));if(n.length===0)return null;let s=n.slice(0,100).map(r=>{let i=r.relPosixPath.lastIndexOf("/"),c=i>=0?r.relPosixPath.slice(i+1):r.relPosixPath,l=i>=0?r.relPosixPath.slice(0,i):"",p=`project://${r.relPosixPath}`;return{id:`yscb:git:file:${r.relPosixPath}`,label:`${r.badge}  ${c}`,description:l,tooltip:`[${r.badge}] ${r.relPosixPath} (Click for Git Diff)`,icon:"diff",icon_color:r.badgeColor,command:{kind:"open_git_diff",target_uri:p},resource_uri:p,resource_kind:"file"}});return n.length>100&&s.push({id:"yscb:git:overflow",label:`… and ${n.length-100} more changed file(s)`,icon:"ellipsis",icon_color:"muted"}),{id:"yscb:git:changed",label:`Changed Files (${n.length})`,icon:"git-branch",icon_color:"blue",expanded:!1,children:s}}function Oo(t,e){if(!e)return[...t];let n=[...t],s=n.findIndex(r=>Array.isArray(r.children)&&r.children.length>0);return s>=0?n.splice(s,0,e):n.push(e),n}function pe(t){return Tn.has(t)}function $o(t,e,n){if(!No.test(e))throw new Error(`Invalid module ID: '${e}'`);let s=new Set;for(let r of t)typeof r=="string"&&No.test(r)&&s.add(r);return n?s.add(e):s.delete(e),Array.from(s).sort()}function pt(t){let e=Number.isFinite(t)&&t>=0?Math.floor(t):0;if(e<60)return`${e}s`;let n=Math.floor(e/60),s=e%60;if(n<60)return s>0?`${n}m ${s}s`:`${n}m`;let r=Math.floor(n/60),i=n%60;return i>0?`${r}h ${i}m`:`${r}h`}function Lt(t){if(!t||typeof t!="object"||Array.isArray(t))return null;let e=t.draining===!0,n=t.quiesced===!0,s=t.resuming===!0,r=t.reloading_all===!0,i=Array.isArray(t.reloading_modules)?t.reloading_modules.map(p=>String(p)).filter(p=>p.length>0):[],c=typeof t.quiesce_waiters=="number"&&t.quiesce_waiters>0?t.quiesce_waiters:0;if(!e&&!n&&!s&&!r&&i.length===0&&c===0)return null;let l=[];return n&&l.push("quiesced"),e&&l.push("draining"),s&&l.push("resuming"),r&&l.push("reloading_all"),i.length>0&&l.push(`reloading=[${i.join(", ")}]`),typeof t.epoch=="number"&&l.push(`epoch=${t.epoch}`),t.leased===!0&&l.push("leased"),c>0&&l.push(`waiters=${c}`),l.join(", ")}function Se(t,e=0){return typeof t=="number"&&Number.isFinite(t)?t:e}function Po(t){let e=Number.isFinite(t)&&t>=0?Math.floor(t):0;if(e<60)return"<1m";let n=Math.floor(e/60);if(n<60)return`${n}m`;let s=Math.floor(n/60),r=n%60;return r>0?`${s}h ${r}m`:`${s}h`}function jt(t,e,n=null){if(n==="reloading")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · RELOADING",tooltip:`**YS-Codebase Daemon** — Reloading workspace modules...

Click to open the YS-Codebase panel.`,severity:"normal"};if(n==="starting"||t==="CONNECTING")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · STARTING",tooltip:`**YS-Codebase Daemon** — Connecting...

Click to open the YS-Codebase panel.`,severity:"normal"};if(n==="stopping"||t==="STOPPING")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · STOPPING",tooltip:`**YS-Codebase Daemon** — Stopping...

Click to open the YS-Codebase panel.`,severity:"warning"};if(!e||t!=="ONLINE")return{text:"$(circle-slash) YSCB",collapsedTitle:"Daemon · OFFLINE",tooltip:["**YS-Codebase Daemon** — `OFFLINE`","","Daemon is sleeping (will not auto-wake).","","[$(play) Start Daemon](command:yscb.startDaemon) · [$(output) Latest Log](command:yscb.openLatestDaemonLog)"].join(`
`),severity:"normal"};let s=Math.round(Se(e.daemon_rss_mb)),r=e.idle_ttl_remaining_sec===null?"exempt":`~${Po(Se(e.idle_ttl_remaining_sec))}`,i=Po(Se(e.uptime_sec)),c=Array.isArray(e.degraded_modules)?e.degraded_modules:[],l=Se(e.background_error_count),p=Array.isArray(e.active_locks)?e.active_locks:[],b=Array.isArray(e.active_tier1_workers)?e.active_tier1_workers:[],g=Math.max(Se(e.total_in_flight_tasks),Array.isArray(e.in_flight_tasks)?e.in_flight_tasks.length:0),k=Se(e.active_foreground_calls)+Se(e.active_background_turns),w=Lt(e.quiesce_state),N=e.quiesce_state,M=String(e.state||"UNKNOWN").toUpperCase(),_=M==="RELOADING"||!!(N&&typeof N=="object"&&!Array.isArray(N)&&(N.reloading_all===!0||Array.isArray(N.reloading_modules)&&N.reloading_modules.length>0)),W=!_&&(g>0||k>0||M!=="READY"),R=[];c.length>0&&R.push(`degraded:${c.length}`),l>0&&R.push(`bgErr:${l}`);let B="normal",v=_||W?"$(sync~spin)":"$(pulse)";R.length>0?(B=c.length>0?"error":"warning",v="$(warning)"):w&&!_&&(B="warning",v="$(debug-pause)");let C=`${v} YSCB`,V=_?`Daemon · RELOADING (${s}M)`:W?`Daemon · RUNNING (${s}M)`:R.length>0?`Daemon · ${M} (${R.join(", ")})`:`Daemon · READY (${s}M)`,Q=[`**YS-Codebase Daemon** — \`${_?"RELOAD":W?"RUNNING":M}\``,"",`- **PID / Port**: \`${e.pid}\` / \`${e.port}\``,`- **Memory / Uptime**: \`~${s} MiB\` · \`${i}\``,`- **Idle TTL**: \`${r}\``,`- **Tasks**: handled \`${Se(e.tasks_handled)}\` · in-flight \`${g}\` · workers \`${b.length}\``,`- **Health**: locks \`${p.length}\` · degraded \`${c.length}\` · bg errors \`${l}\``];return w&&Q.push(`- **Quiesce**: \`${w}\``),Q.push("","[$(refresh) Reload](command:yscb.reloadDaemon) · [$(debug-stop) Stop](command:yscb.stopDaemon) · [$(output) Daemon Log](command:yscb.openLatestDaemonLog)"),{text:C,collapsedTitle:V,tooltip:Q.join(`
`),severity:B}}function q(t,e=0){return typeof t=="number"&&Number.isFinite(t)?t:e}function Io(t,e,n,s,r,i){let c=Object.entries(i).map(([E,$])=>({scheme:E,rel:$})),l=[...s].sort((E,$)=>$.duration_ms-E.duration_ms).slice(0,8).map(E=>({taskId:E.task_id,avgMs:E.duration_ms,count:E.count,sourceUri:E.source_uri}));if(!e||t!=="ONLINE"){let E=n==="starting"||t==="CONNECTING"?"STARTING":n==="stopping"||t==="STOPPING"?"STOPPING":"OFFLINE";return{connectionState:t,busyAction:n,online:!1,badgeText:E,badgeTone:E==="OFFLINE"?"muted":"yellow",pidPort:"-",ttlText:"-",ttlPercent:0,memoryValue:"-",memorySub:"-",uptimeValue:"-",uptimeSub:"-",tasksValue:"0",healthValue:"-",healthSub:"0L · 0E",healthTone:"muted",inFlightCount:0,inFlightTask:"",inFlightTooltip:"Daemon is sleeping (zero auto-wake).",alerts:[],workers:[],schedules:[],perfRows:l,logs:r,uriSpaces:c}}let p=e.quiesce_state,b=Lt(p),g=String(e.state||"UNKNOWN").toUpperCase(),k=n==="reloading"||g==="RELOADING"||!!(p&&typeof p=="object"&&!Array.isArray(p)&&(p.reloading_all===!0||Array.isArray(p.reloading_modules)&&p.reloading_modules.length>0)),w=Array.isArray(e.in_flight_tasks)?e.in_flight_tasks:[],N=Math.max(q(e.total_in_flight_tasks),w.length),M=q(e.queued_background_events),_=q(e.active_foreground_calls)+q(e.active_background_turns),W=!k&&(N>0||_>0||g!=="READY"),R=Array.isArray(e.degraded_modules)?e.degraded_modules:[],B=Array.isArray(e.recent_background_errors)?e.recent_background_errors:[],v=Math.max(q(e.background_error_count),B.length),C=Array.isArray(e.active_locks)?e.active_locks:[],V=Array.isArray(e.active_tier1_workers)?e.active_tier1_workers:[],Z=Array.isArray(e.periodic_schedules)?e.periodic_schedules:[],Q=k?"RELOAD":W?"RUNNING":g,H="green";R.length>0||v>0?(R.length>0&&(Q="DEGRADED"),H="red"):(k||b)&&(H="yellow");let fe=e.idle_ttl_remaining_sec,Ue=fe===null?"exempt":pt(q(fe)),me=fe===null?100:Math.max(0,Math.min(100,Math.round(q(fe)/600*100))),Me=V.reduce((E,$)=>E+q($.rss_mb),0),he=V.length>0?`+${Me.toFixed(0)}M · ${V.length}w`:"daemon",ie=[];for(let E of R)ie.push({tone:"red",text:`Degraded: ${E}`});b&&ie.push({tone:"yellow",text:`Quiesce: ${b}`});for(let E of B.slice(0,5)){let $=E;ie.push({tone:"red",text:`${String($.code??"BG_ERROR")}: ${String($.task_id??"unknown")} — ${String($.message??"")}`})}let Ee=[];for(let E of C.slice(0,6)){let $=E,K=`Lock ${String($.name??"?")} [${String($.mode??"locked")}]`;Ee.push(K),ie.push({tone:"muted",text:K})}let ve=w.map(E=>{let $=E,K=String($.task_id??"unknown"),J=String($.priority??"fg"),F=Math.round(q($.elapsed_ms));return{taskId:K,prio:J,elapsed:F}}),Ge=N+M,ae="";ve.length>0?ae=ve[0].taskId:M>0?ae="queued":k?ae="reloading":g!=="READY"?ae=g.toLowerCase():_>0&&(ae="background");let Ne=ve.map((E,$)=>`${$+1}. ${E.taskId} [${E.prio}] ${E.elapsed}ms`);N>ve.length&&Ne.push(`… +${N-ve.length} more active`),M>0&&Ne.push(`Queued background events: ${M}`);let je=Ne.length>0?Ne.join(`
`):k?"Daemon is reloading modules.":g!=="READY"?`Daemon phase: ${g}`:_>0?`Active daemon turns: ${_}`:"No active or queued tasks.",ht=V.map(E=>{let $=E,K=String($.group??"worker"),J=q($.pid),F=q($.rss_mb).toFixed(1),Pe=q($.peak_rss_mb).toFixed(0),ge=q($.recycle_count);return{group:K,meta:`${J} · ${F}M/${Pe}M${ge>0?` r${ge}`:""}`}}),gt=Z.map(E=>{let $=E.next_due_in_sec===null?"":` · ${pt(E.next_due_in_sec)}`,K=E.in_flight?"RUN":E.enabled?"ON":"OFF";return{taskId:E.task_id,enabled:E.enabled,meta:`${K} ${Math.round(E.interval_sec)}s${$}`}});return{connectionState:t,busyAction:n,online:!0,badgeText:Q,badgeTone:H,pidPort:`${e.pid}:${e.port}`,ttlText:Ue,ttlPercent:me,memoryValue:`${q(e.daemon_rss_mb).toFixed(1)} MiB`,memorySub:he,uptimeValue:pt(q(e.uptime_sec)),uptimeSub:String(e.boot_id||"").slice(0,8),tasksValue:String(q(e.tasks_handled)),healthValue:R.length>0?"DEGRADED":v>0?"ERROR":b?"QUIESCED":"OK",healthSub:`${C.length}L · ${v}E`,healthTone:R.length>0||v>0?"red":b?"yellow":"",inFlightCount:Ge,inFlightTask:ae,inFlightTooltip:je,alerts:ie,workers:ht,schedules:gt,perfRows:l,logs:r,uriSpaces:c}}var Bt=`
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
`,Ft=`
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
`,Rn=`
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
`;function Lo(t){return`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${t}'; script-src 'nonce-${t}';">
<style nonce="${t}">${Bt}</style>
</head>
<body>
<div id="root"><div class="empty-msg">Loading Daemon status…</div></div>
<script nonce="${t}">
const vscode = acquireVsCodeApi();
function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
${Ft}
${Rn}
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
</html>`}function jo(t){return`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${t}'; script-src 'nonce-${t}';">
<style nonce="${t}">${Bt}</style>
</head>
<body>
<div id="root"><div class="empty-msg">Loading Daemon profiling…</div></div>
<script nonce="${t}">
const vscode = acquireVsCodeApi();
const openState = new Map();
function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
${Ft}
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
</html>`}function Bo(t,e){let n=new Map;t&&(n.set("__header__",{id:"__header__",label:t.title,command:t.command??null,resource_uri:t.resource_uri??null,resource_kind:t.resource_kind??"",action_ids:t.action_ids??[],action_args:t.action_args??{}}),t.breadcrumb_label&&n.set("__breadcrumb__",{id:"__breadcrumb__",label:t.breadcrumb_label,command:t.breadcrumb_command??null,resource_uri:t.breadcrumb_resource_uri??t.breadcrumb_command?.target_uri??null,resource_kind:"file"}));let s=r=>{for(let i of r)n.set(i.id,i),Array.isArray(i.children)&&i.children.length>0&&s(i.children)};return s(e),n}function Fo(t,e){return`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${t}'; script-src 'nonce-${t}';">
<style nonce="${t}">${Bt}</style>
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
${Ft}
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
    const cleanTitle = String(hc.title || "").replace(/^[★☁]s*/, "");
    const cleanBc = String(hc.breadcrumb_label || "").replace(/^↑s*/, "");
    const hasProg = typeof hc.progress_done === "number" && typeof hc.progress_total === "number" && hc.progress_total > 0;
    const alignWithIco = Boolean(cleanBc) || hasProg;
    const cardClick = hc.command ? ' data-click-node="__header__"' : '';
    html += '<div class="card' + (hc.command ? ' clickable' : '') + '"' + cardClick + ctxAttr(ctxMap["__header__"]) + '>';
    if (cleanBc) {
      const bcClick = hc.breadcrumb_command ? ' data-click-node="__breadcrumb__"' : '';
      html += '<div class="card-top-row">'
        + '<div class="breadcrumb"' + bcClick + ctxAttr(ctxMap["__breadcrumb__"]) + '>'
        + svgIcon("arrow-up", "muted") + '<span class="bc-txt">' + esc(cleanBc) + '</span></div>'
        + (hc.badge ? badgeHtml(hc.badge, hc.badge_tone) : '')
        + '</div>'
        + '<div class="title-line with-ico">'
        + svgIcon("dot", "muted") + '<span class="title-txt">' + esc(cleanTitle) + '</span></div>';
    } else if (alignWithIco) {
      html += '<div class="card-top-row">'
        + '<div class="title-line inline-title with-ico">'
        + svgIcon("dot", "muted") + '<span class="title-txt">' + esc(cleanTitle) + '</span></div>'
        + (hc.badge ? badgeHtml(hc.badge, hc.badge_tone) : '')
        + '</div>';
    } else {
      html += '<div class="card-top-row">'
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
</html>`}var Vo=Y(require("node:crypto"));function Mn(t){return["--cold","--json","config","inspect","--",t]}function On(t,e,n,s){return["--cold","--json","config","set",...s?["--local"]:[],"--",t,e,JSON.stringify(n)]}function $n(t,e){return["--cold","--json","config","unset","--local","--",t,e]}function Le(t,e,n,s){if(!t||typeof t!="object"||Array.isArray(t)||n>16)return!1;let r=t;if(r.writeOnly===!0||r["x-yscb-secret"]===!0)return!0;if(typeof r.$ref=="string"){let i=r.$ref;if(!s.has(i)){let c=/^#\/(?:\$defs|definitions)\/(.+)$/.exec(i),l=e.$defs??e.definitions;if(c&&l&&typeof l=="object"&&Object.prototype.hasOwnProperty.call(l,c[1])){let p=new Set(s);if(p.add(i),Le(l[c[1]],e,n+1,p))return!0}}}for(let i of["properties","patternProperties"]){let c=r[i];if(c&&typeof c=="object"&&!Array.isArray(c)){for(let l of Object.values(c))if(Le(l,e,n+1,s))return!0}}for(let i of["additionalProperties","items"]){let c=r[i];if(c&&typeof c=="object"){if(Array.isArray(c)){for(let l of c)if(Le(l,e,n+1,s))return!0}else if(Le(c,e,n+1,s))return!0}}for(let i of["anyOf","oneOf","allOf"]){let c=r[i];if(Array.isArray(c)){for(let l of c)if(Le(l,e,n+1,s))return!0}}return!1}function Wo(t,e){if(!t||typeof t!="object")return!1;let n=t.properties;return!n||typeof n!="object"||Array.isArray(n)||!Object.prototype.hasOwnProperty.call(n,e)?!1:Le(n[e],t,0,new Set)}async function Vt(t){if(t.rpc.getState()==="ONLINE"){let s=await t.rpc.callTask("core.config.inspect",{module:t.modId},{priority:"background",allowConditional:!1}),r=ye(s),i=We(r,"data")??r;if(i)return{mode:"online",data:i}}if(t.loadLocalWhileSleeping){let s=await t.headless.run(Mn(t.modId),!1),r=JSON.parse(s.stdout);if("ok"in r&&r.ok!==!0){let l=r.error,p=typeof l?.message=="string"?l.message:"Cold config inspect failed.";throw new Error(p)}let i=r.value&&typeof r.value=="object"&&!Array.isArray(r.value)?r.value:void 0;return{mode:"cold_local",data:i?.data??i??r.data??r}}let{schema:e,projectLayer:n}=So(t.realProjectRoot,t.realYscbRoot,t.modId);return{mode:"offline",data:{module:t.modId,effective:n,schema:e,project_layer:n,local_layer:void 0,configured_local_secrets:void 0}}}async function Wt(t){if(t.isSecret){if(t.typedValue===""||t.typedValue===null)return{skipped:!0,transport:"none"};t.rpc.getState()!=="ONLINE"&&(t.onStatus?.("Starting daemon to store secret securely..."),await t.headless.run(["--json","daemon","start"],!1),await t.rpc.waitForOnline(t.wakeTimeoutMs??1e4))}if(t.isSecret||t.rpc.getState()==="ONLINE"){let e=await t.rpc.callTask("core.config.set",{module:t.modId,key:t.key,value:JSON.stringify(t.typedValue),local:t.isSecret||t.local},{priority:"foreground",allowConditional:!0});return ye(e),{transport:"rpc"}}return await t.headless.run(On(t.modId,t.key,t.typedValue,t.local),!1),{transport:"cold_cli"}}async function Jt(t){if(t.rpc.getState()==="ONLINE"){let e=await t.rpc.callTask("core.config.unset",{module:t.modId,key:t.key,local:!0},{priority:"foreground",allowConditional:!0});return ye(e),{transport:"rpc"}}return await t.headless.run($n(t.modId,t.key),!1),{transport:"cold_cli"}}function Je(){return Vo.randomBytes(16).toString("base64url")}function Jo(t,e,n){let s=JSON.stringify(n).replace(/</g,"\\u003c").replace(/>/g,"\\u003e"),r=e.replace(/[<>&"']/g,"");return`<!DOCTYPE html>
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
</html>`}function Uo(t){return{run:(e,n=!1)=>{let s=t.resolvePy();return go({pythonExe:s.executable,launcherFlags:s.launcherFlags,realYscbEntryPath:t.realYscbEntryPath,realHostDir:t.realHostDir,argv:e,agentEnvPrefixes:t.agentEnvPrefixes,isSecret:n})}}}var mt=class{constructor(e=new Set){this.allowedActionIds=e}emitter=new d.EventEmitter;onDidChangeTreeData=this.emitter.event;nodes=[];setNodes(e){this.nodes=e,this.emitter.fire()}getTreeItem(e){let s=Array.isArray(e.children)&&e.children.length>0?e.expanded?d.TreeItemCollapsibleState.Expanded:d.TreeItemCollapsibleState.Collapsed:d.TreeItemCollapsibleState.None,r=new d.TreeItem(e.label,s);if(r.id=e.id,r.description=e.description,r.tooltip=e.tooltip||e.description||e.label,e.icon){let c={green:"testing.iconPassed",yellow:"list.warningForeground",red:"testing.iconFailed",blue:"textLink.foreground",muted:"disabledForeground"},l=e.icon_color?c[e.icon_color]:void 0;r.iconPath=l?new d.ThemeIcon(e.icon,new d.ThemeColor(l)):new d.ThemeIcon(e.icon)}e.command&&(r.command={command:"yscb._dispatchNodeCommand",title:e.label,arguments:[e.command]});let i=Ao(e,this.allowedActionIds);return i&&(r.contextValue=i),r}getChildren(e){return e?e.children??[]:this.nodes}dispose(){this.emitter.dispose()}};function ft(t){try{return Ho.createHash("sha256").update(Ce.readFileSync(t)).digest("hex")}catch{return null}}function In(t){let e=d.window.createOutputChannel("YS-Codebase");t.subscriptions.push(e);let n=t.extensionPath,s=j.join(n,"yscb-workspace.json"),r=Re(s),i=d.workspace.workspaceFolders?.[0];if(!r||!i){e.appendLine("[yscb] Missing yscb-workspace.json or workspace folder; standing by.");return}let c=ft(j.join(n,"package.json")),l=ft(j.join(n,"dist","extension.js")),p="",b=o=>{let a=o!==void 0?o:Re(s);if(!a)return;let u=ft(j.join(n,"package.json")),f=ft(j.join(n,"dist","extension.js")),h=c!==null&&u!==null&&u!==c||l!==null&&f!==null&&f!==l,m=u!==null&&u!==a.package_json_sha256||f!==null&&f!==a.extension_bundle_sha256;if(h||m){let P=`${u??""}:${f??""}:${a.package_json_sha256}:${a.extension_bundle_sha256}`;if(P===p)return;p=P,e.appendLine("[yscb] Extension manifest or bundle updated on disk; reload window recommended."),d.window.showInformationMessage("YSCB workspace extension updated. Reload window to apply.","Reload Window").then(x=>{x==="Reload Window"&&d.commands.executeCommand("workbench.action.reloadWindow")})}};b();let g=Ce.realpathSync.native(i.uri.fsPath),k=Ce.realpathSync.native(j.resolve(g,r.host_dir_rel)),w=Ce.realpathSync.native(j.resolve(g,r.yscb_root_rel)),N=j.resolve(g,r.yscb_entry_rel),M=j.join(w,".cache","daemon","daemon.json"),_={realProjectRoot:g,realHostDir:k,realYscbRoot:w,uriMounts:r.uri_mounts??{project:"."}},W=new et,R=()=>{let o=d.workspace.getConfiguration("python").get("defaultInterpreterPath")??"";return W.resolve(k,r.python_executable_hint,o)},B=Uo({resolvePy:R,realYscbEntryPath:N,realHostDir:k,agentEnvPrefixes:r.agent_env_prefixes??[]}),v=new st(M,w,k,o=>e.appendLine(`[rpc] ${o}`));t.subscriptions.push({dispose:()=>v.dispose()});let C=new dt;t.subscriptions.push({dispose:()=>C.dispose()});let V=new ut,Z=new Map,Q=o=>{if(!o||typeof o!="object")return;let a=o;if(typeof a.yscbViewId=="string"&&typeof a.yscbNodeId=="string")return Z.get(a.yscbViewId)?.get(a.yscbNodeId);if(typeof a.id=="string"&&typeof a.label=="string")return o},H=null,fe=!1,Ue=!1,me=null,Me=o=>{me&&(clearTimeout(me),me=null),Ue!==o&&(Ue=o,d.commands.executeCommand("setContext","yscb.daemonHover",o))};d.commands.executeCommand("setContext","yscb.daemonHover",!1);let he=null,ie=!1,Ee=null,ve="",Ge="",ae=(o=!1)=>{if(!Ee)return;let a=JSON.stringify(Ee);H&&fe&&(o||a!==ve)&&(ve=a,H.webview.postMessage({type:"daemonState",payload:Ee})),he&&ie&&(o||a!==Ge)&&(Ge=a,he.webview.postMessage({type:"daemonState",payload:Ee}))},Ne=async()=>{},je=()=>{},ht={resolveWebviewView(o){H=o,fe=!1,o.webview.options={enableScripts:!0},o.webview.html=Lo(Je()),o.webview.onDidReceiveMessage(a=>{if(a?.type==="ready")fe=!0,ae(!0);else if(a?.type==="hover")if(a.active===!0)Me(!0);else{me&&clearTimeout(me);let u=a.towardHeader===!0?2500:150;me=setTimeout(()=>{me=null,Me(!1)},u)}}),o.onDidChangeVisibility(()=>{je(),o.visible?C.triggerNow("builtin:daemon"):Me(!1)}),o.onDidDispose(()=>{Me(!1),H===o&&(H=null,fe=!1)}),je()}},gt={resolveWebviewView(o){he=o,ie=!1,o.webview.options={enableScripts:!0},o.webview.html=jo(Je()),o.webview.onDidReceiveMessage(async a=>{a?.type==="ready"?(ie=!0,ae(!0)):a?.type==="openUri"&&typeof a.uri=="string"&&await Ne({kind:"open_file",target_uri:a.uri})}),o.onDidChangeVisibility(()=>{o.visible&&C.triggerNow("builtin:daemon")}),o.onDidDispose(()=>{he===o&&(he=null,ie=!1)})}},E=new mt(new Set(["hide_module","unhide_module"]));t.subscriptions.push(d.window.registerWebviewViewProvider("yscb.daemonRuntime",ht,{webviewOptions:{retainContextWhenHidden:!1}}),d.window.registerWebviewViewProvider("yscb.daemonProfiling",gt,{webviewOptions:{retainContextWhenHidden:!1}}),E);let $=d.window.createTreeView("yscb.modulesConfig",{treeDataProvider:E}),K=d.window.createStatusBarItem(d.StatusBarAlignment.Left,100);K.command="workbench.view.extension.yscb-explorer",K.show(),t.subscriptions.push($,K);let J=null,F=new Set(Array.isArray(r.hidden_modules)?r.hidden_modules:[]),Pe=new Set(F),ge=0,Be=0,Gt=Promise.resolve(),zo=new ct(w),bt=new tt(w),He=[],yt=[],vt=[],Te=()=>{},ce=null,wt=new Map;t.subscriptions.push(d.window.onDidCloseTerminal(o=>{let a=wt.get(o);a!==void 0&&(wt.delete(o),o.exitStatus&&o.exitStatus.code&&o.exitStatus.code!==0&&d.window.showWarningMessage(`YSCB task '${a}' exited with code ${o.exitStatus.code}.`),C.triggerNow("builtin:daemon"))}));let ze=(o,a)=>{let u=R(),f=process.platform==="win32"?"windows":process.platform==="darwin"?"osx":"linux",h=d.workspace.getConfiguration("terminal.integrated").get(`env.${f}`)??{},m=d.window.createTerminal({name:`YSCB: ${o}`,shellPath:u.executable,shellArgs:[...u.launcherFlags,N,...a],cwd:k,env:ho(process.env,h,r.agent_env_prefixes??[])});wt.set(m,o),m.show(!1)},Ht=async o=>{let a=d.window.createWebviewPanel(`yscbConfig.${o}`,`YSCB Config: ${o}`,d.ViewColumn.Active,{enableScripts:!0,retainContextWhenHidden:!1}),u=Je(),f;try{f=await Vt({modId:o,rpc:v,realProjectRoot:g,realYscbRoot:w,headless:B})}catch(y){a.dispose(),d.window.showErrorMessage(y instanceof Error?y.message:String(y));return}let h=f.mode==="cold_local",m=f.data.schema,P=(y,S)=>{o==="vscode-support"&&y==="hidden_modules"&&Array.isArray(S.data.effective?.hidden_modules)&&(F=new Set(S.data.effective.hidden_modules.filter(I=>typeof I=="string")),Pe=new Set(F),Te())},x=async y=>{let S=await Vt({modId:o,rpc:v,realProjectRoot:g,realYscbRoot:w,loadLocalWhileSleeping:(h||y)&&v.getState()!=="ONLINE",headless:B});return S.mode==="cold_local"&&(h=!0),S.data.schema&&(m=S.data.schema),S};a.webview.html=Jo(u,o,f),a.webview.onDidReceiveMessage(async y=>{try{if(y.type==="loadLocal"){h=!0;let S=await x(!0);await a.webview.postMessage({type:"state",payload:S})}else if(y.type==="save"&&typeof y.key=="string"){let S=Wo(m,y.key)||!!y.isSecret,I=S||!!y.local;await Wt({modId:o,key:y.key,typedValue:y.value,local:I,isSecret:S,rpc:v,headless:B,onStatus:te=>void a.webview.postMessage({type:"status",text:te})});let z=await x(I);P(y.key,z),await a.webview.postMessage({type:"state",payload:z})}else if(y.type==="clearSecret"&&typeof y.key=="string"){if(await d.window.showWarningMessage(`Clear local secret '${o}.${y.key}'?`,{modal:!0},"Clear")!=="Clear")return;await Jt({modId:o,key:y.key,rpc:v,headless:B});let I=await x(!0);await a.webview.postMessage({type:"state",payload:I})}else if(y.type==="unsetLocal"&&typeof y.key=="string"){await Jt({modId:o,key:y.key,rpc:v,headless:B});let S=await x(!0);P(y.key,S),await a.webview.postMessage({type:"state",payload:S}),await a.webview.postMessage({type:"status",text:`Reset '${y.key}' local override.`})}}catch(S){let I=S instanceof Error?S.message:String(S);await a.webview.postMessage({type:"status",text:`Error: ${I}`})}})},De=async(o,a,u)=>{if(a)try{let f=oe(a,_,!1);if(!f.exists){d.window.showInformationMessage(`File does not exist yet: ${f.relPath}`);return}let h=d.Uri.file(f.realPath);if(o==="open_file"){let m=await d.workspace.openTextDocument(h),P=await d.window.showTextDocument(m);if(typeof u=="number"&&u>=1){let x=new d.Position(u-1,0);P.selection=new d.Selection(x,x),P.revealRange(new d.Range(x,x))}}else if(o==="open_preview")if(f.realPath.toLowerCase().endsWith(".md"))await d.commands.executeCommand("markdown.showPreview",h);else{let m=await d.workspace.openTextDocument(h);await d.window.showTextDocument(m)}else if(o==="open_preview_side")if(f.realPath.toLowerCase().endsWith(".md"))await d.commands.executeCommand("markdown.showPreviewToSide",h);else{let m=await d.workspace.openTextDocument(h);await d.window.showTextDocument(m,d.ViewColumn.Beside)}else if(o==="reveal_in_explorer")await d.commands.executeCommand("revealInExplorer",h);else if(o==="copy_relative_path"){let m=j.relative(g,f.realPath).replace(/\\/g,"/");await d.env.clipboard.writeText(m||".")}else o==="copy_path"&&await d.env.clipboard.writeText(f.realPath)}catch(f){d.window.showErrorMessage(f instanceof Error?f.message:String(f))}},Ye=async o=>{try{if(o.kind==="open_file"&&o.target_uri){let a=oe(o.target_uri,_,!1);if(!a.exists){d.window.showInformationMessage(`File does not exist yet: ${a.relPath}`);return}if(o.preview===!0&&a.realPath.toLowerCase().endsWith(".md")){await d.commands.executeCommand("markdown.showPreview",d.Uri.file(a.realPath));return}let u=await d.workspace.openTextDocument(d.Uri.file(a.realPath)),f=await d.window.showTextDocument(u);if(typeof o.line=="number"&&o.line>=1){let h=new d.Position(o.line-1,0);f.selection=new d.Selection(h,h),f.revealRange(new d.Range(h,h))}}else if(o.kind==="open_git_diff"&&o.target_uri){let a=oe(o.target_uri,_,!1);if(!a.exists){d.window.showInformationMessage(`File does not exist yet: ${a.relPath}`);return}let u=d.Uri.file(a.realPath);try{await d.commands.executeCommand("git.openChange",u)}catch{let f=await d.workspace.openTextDocument(u);await d.window.showTextDocument(f)}}else if(o.kind==="open_diff"&&o.left_uri&&o.right_uri){let a=oe(o.left_uri,_,!1),u=oe(o.right_uri,_,!1);if(!a.exists||!u.exists){d.window.showInformationMessage(`File does not exist yet: ${a.exists?u.relPath:a.relPath}`);return}await d.commands.executeCommand("vscode.diff",d.Uri.file(a.realPath),d.Uri.file(u.realPath),`${a.relPath} ↔ ${u.relPath}`)}else if(o.kind==="open_config"&&o.target_module)await Ht(o.target_module);else if(o.kind==="run_task"&&o.task_id){let a=bt.lookup(o.task_id);ze(o.task_id,rt(o.task_id,o.args,a))}else if(o.kind==="pick_and_run"&&o.task_id&&o.pick_arg_key&&Array.isArray(o.pick_items)){let a=await d.window.showQuickPick(o.pick_items.map(h=>({label:h.label,description:h.description,value:h.value})),{placeHolder:o.pick_placeholder||"Select option"});if(!a)return;let u={...o.args??{},[o.pick_arg_key]:a.value},f=bt.lookup(o.task_id);ze(o.task_id,rt(o.task_id,u,f))}}catch(a){d.window.showErrorMessage(a instanceof Error?a.message:String(a))}};Ne=Ye,t.subscriptions.push(d.commands.registerCommand("yscb._dispatchNodeCommand",Ye));let zt="",Yt="",qt=null,Kt=null,Xt=o=>{if(!H)return;H.description=void 0;let a=H.visible?"Daemon & Runtime":o;H.title!==a&&(H.title=a)};je=()=>{let o=jt(v.getState(),ce,J);Xt(o.collapsedTitle)};let we=()=>{let o=v.getState(),a=o==="ONLINE";Kt!==a&&(Kt=a,d.commands.executeCommand("setContext","yscb.daemonOnline",a));let u=jt(o,ce,J);if(Xt(u.collapsedTitle),u.text!==zt&&(zt=u.text,K.text=u.text),u.tooltip!==Yt){Yt=u.tooltip;let f=new d.MarkdownString(u.tooltip,!0);f.isTrusted=!0,K.tooltip=f}u.severity!==qt&&(qt=u.severity,K.backgroundColor=u.severity==="error"?new d.ThemeColor("statusBarItem.errorBackground"):u.severity==="warning"?new d.ThemeColor("statusBarItem.warningBackground"):void 0)},xt=()=>{let o=j.join(g,".vscode","schemas","config"),a=new Set(["core"]);try{for(let m of Ce.readdirSync(o))m.endsWith(".schema.json")&&a.add(m.slice(0,-12))}catch{}let u=new Set;for(let m of r.contributes?.views??[])u.add(m.owner);for(let m of r.contributes?.status_bar??[])u.add(m.owner);for(let m of r.contributes?.diagnostics??[])u.add(m.owner);let f=new Set([...a,...u,...F]),h=Array.from(f).sort();E.setNodes(h.map(m=>{let P=pe(m),x=!P&&F.has(m),y=a.has(m),S=!P&&(u.has(m)||x);return{id:`mod:${m}`,label:m,description:x?"hidden":"",tooltip:y?`Click to open Config GUI for ${m}`:`${m} (UI module)`,icon:x?"eye-closed":"settings-gear",icon_color:x?"muted":"",command:y?{kind:"open_config",target_module:m}:null,action_ids:S?[x?"unhide_module":"hide_module"]:[],action_args:S?{hide_module:{module:m},unhide_module:{module:m}}:void 0}}))},Qt=!1,kt=()=>{},Yo=async()=>{if(v.getState()==="ONLINE")try{ce=await v.queryStatus()}catch{ce=null}else ce=null,V.reset();if(ce&&V.observeSnapshot(ce.boot_id,ce.tasks_handled)&&kt(),we(),!Qt||H&&H.visible||he&&he.visible){Qt=!0;let o=zo.scan(),a={latestDaemonLogUri:It(w,"daemon"),latestPerfLogUri:o.latestPerfLogUri},u=Co(ce?.profiler_summary,o.entries);Ee=Io(v.getState(),ce,J,u,a,_.uriMounts),ae()}};C.register("builtin:daemon",Yo,!0);let _t=null,Zt=new WeakSet,qe=()=>{for(let o of He)o.includeGitChanges&&C.scheduleDebounced(o.viewId)},eo=o=>{Zt.has(o)||(Zt.add(o),t.subscriptions.push(o.state.onDidChange(qe)))},qo=async()=>{let o=d.extensions.getExtension("vscode.git");if(o)try{let u=(o.isActive?o.exports:await o.activate())?.getAPI?.(1);if(!u)return;_t=u;for(let f of u.repositories??[])eo(f);t.subscriptions.push(u.onDidOpenRepository(f=>{eo(f),qe()}),u.onDidCloseRepository(()=>qe())),qe()}catch{}},Ko=o=>o===7||o===1?{badge:"U",badgeColor:"green"}:o===6||o===2?{badge:"D",badgeColor:"red"}:o===3?{badge:"R",badgeColor:"blue"}:o>=12&&o<=16?{badge:"!",badgeColor:"red"}:{badge:"M",badgeColor:"yellow"},Xo=()=>{if(!_t)return[];let o=new Map;for(let a of _t.repositories??[]){let u=[...a.state.mergeChanges??[],...a.state.workingTreeChanges??[],...a.state.indexChanges??[]];for(let f of u){if(!f?.uri?.fsPath)continue;let h=j.relative(g,f.uri.fsPath).replace(/\\/g,"/");if(!(!h||h.startsWith("..")||j.isAbsolute(h))&&!o.has(h)){let m=Ko(f.status);o.set(h,{relPosixPath:h,...m})}}}return Array.from(o.values())},Qo=o=>{let a=[];for(let u of o??[])try{let f=oe(u,_,!0),h=j.relative(g,f.realPath).replace(/\\/g,"/");h&&!h.startsWith("..")&&a.push(h)}catch{}return a},Zo=o=>{let a=new Set(o.item_actions.map(L=>L.id)),u=o.render_mode==="dashboard",f=o.include_git_changes===!0,h=f?Qo(o.git_changes_exclude_uris):[],m=null,P=null,x=null,y=!1,S=null,I=null,z=()=>{x&&y&&P&&x.webview.postMessage({type:"viewState",payload:P})};if(u){let L={resolveWebviewView(D){x=D,y=!1,D.webview.options={enableScripts:!0},D.webview.html=Fo(Je(),o.view_id),D.webview.onDidReceiveMessage(async ne=>{if(ne?.type==="ready")y=!0,z();else if(ne?.type==="clickNode"&&typeof ne.nodeId=="string"){let ee=Z.get(o.view_id)?.get(ne.nodeId);ee?.command&&await Ye(ee.command)}}),D.onDidChangeVisibility(()=>{C.setVisible(o.view_id,D.visible),D.visible&&z()}),D.onDidDispose(()=>{x===D&&(x=null,y=!1)}),C.setVisible(o.view_id,D.visible),C.triggerNow(o.view_id)}};t.subscriptions.push(d.window.registerWebviewViewProvider(o.view_id,L,{webviewOptions:{retainContextWhenHidden:!1}}))}else S=new mt(a),I=d.window.createTreeView(o.view_id,{treeDataProvider:S}),t.subscriptions.push(S,I),I.onDidChangeVisibility(L=>C.setVisible(o.view_id,L.visible));He.push({owner:o.owner,viewId:o.view_id,includeGitChanges:f,clearView:()=>{S&&I?(S.setNodes([]),I.message=void 0):(Z.delete(o.view_id),P={header_card:null,nodes:[],empty_message:"",context_map:{}},z())},resetDedup:()=>{m=null}});let te=`yscb.viewCache.${o.view_id}`,xe=async()=>{let L=null,D=!1;if(v.getState()==="ONLINE")try{V.recordSelfDispatch();let O=await v.callTask(o.provider_task,{},{priority:"background",allowConditional:!1}),re=ye(O);re&&typeof re=="object"&&!Array.isArray(re)&&(L=re,D=!0)}catch(O){e.appendLine(`[view:${o.view_id}] ${O instanceof Error?O.message:String(O)}`)}else o.offline_snapshot_uri&&(L=$t(o.offline_snapshot_uri,_,O=>e.appendLine(`[view:${o.view_id}] ${O}`)));if(!pe(o.owner)&&F.has(o.owner))return;L||(L=t.workspaceState.get(te)??null);let ne=L?Do(L):[],ee=f?Oo(ne,Mo(Xo(),h)):ne,A={header_card:L?.header_card??null,nodes:ee,empty_message:L?.empty_message??""},T=JSON.stringify(A);if(T!==m){if((D||o.offline_snapshot_uri)&&L)try{await t.workspaceState.update(te,L)}catch(O){e.appendLine(`[view:${o.view_id}] cache persist failed: ${O instanceof Error?O.message:String(O)}`)}if(m=T,u){let O=Bo(A.header_card,ee);Z.set(o.view_id,O);let re={};for(let[Fe,le]of O.entries()){let Ve=Ro(o.view_id,Fe,le,a);Ve&&(re[Fe]=Ve)}P={...A,context_map:re},z()}else S&&I&&(S.setNodes(ee),I.message=ee.length===0&&L?.empty_message?L.empty_message:void 0)}};C.register(o.view_id,xe,u?!1:!!I?.visible);let ke=(L,D)=>{t.subscriptions.push(d.commands.registerCommand(L,async ne=>{let ee=Q(ne);if(D.confirm_message&&await d.window.showWarningMessage(D.confirm_message,{modal:!0},"Confirm")!=="Confirm")return;let A={...D.default_args,...ee?.action_args?.[D.id]??{}};if(D.local_command){let T=typeof A.target_uri=="string"&&A.target_uri.trim()?A.target_uri.trim():ue(ee)?.uri,O=typeof A.line=="number"?A.line:ee?.command?.line;await De(D.local_command,T,O);return}if(D.task_id){if(D.security_tier==="safe"&&!D.interactive_tty&&!D.confirm_message&&!D.run_in_terminal&&v.getState()==="ONLINE")try{V.recordSelfDispatch();let T=await v.callTask(D.task_id,A,{priority:"foreground",allowConditional:!1});if(T.ok!==!0){let O=T.error&&typeof T.error=="object"&&!Array.isArray(T.error)?T.error:null;throw new Error(typeof O?.message=="string"?O.message:`Action '${D.title}' failed.`)}C.triggerNow(o.view_id);for(let O of vt)O.owner===o.owner&&C.triggerNow(O.providerId);for(let O of yt)O.owner===o.owner&&C.triggerNow(O.providerId);return}catch(T){d.window.showErrorMessage(T instanceof Error?T.message:String(T));return}ze(D.task_id,rt(D.task_id,A,D))}}))};for(let L of o.header_actions)ke(`yscb.action.${o.owner}.${o.id}.hdr.${L.id}`,L);for(let L of o.item_actions)ke(`yscb.action.${o.owner}.${o.id}.item.${L.id}`,L)};for(let o of r.contributes?.views??[])Zo(o);for(let o of r.contributes?.status_bar??[]){let a=o.alignment==="right"?d.StatusBarAlignment.Right:d.StatusBarAlignment.Left,u=d.window.createStatusBarItem(a,o.priority);t.subscriptions.push(u),yt.push({owner:o.owner,providerId:`sb:${o.id}`,item:u}),C.register(`sb:${o.id}`,async()=>{let f=null;if(v.getState()==="ONLINE")try{V.recordSelfDispatch();let h=await v.callTask(o.provider_task,{},{priority:"background",allowConditional:!1}),m=ye(h);m&&typeof m=="object"&&!Array.isArray(m)&&(f=m)}catch(h){e.appendLine(`[sb:${o.id}] ${h instanceof Error?h.message:String(h)}`),f=null}else o.offline_snapshot_uri&&(f=$t(o.offline_snapshot_uri,_,h=>e.appendLine(`[sb:${o.id}] ${h}`)));if(!pe(o.owner)&&F.has(o.owner)){u.hide();return}if(!f||!f.visible){u.hide();return}u.text=f.text,u.tooltip=f.tooltip,u.backgroundColor=f.severity==="error"?new d.ThemeColor("statusBarItem.errorBackground"):f.severity==="warning"?new d.ThemeColor("statusBarItem.warningBackground"):void 0,u.command=f.command?{command:"yscb._dispatchNodeCommand",title:f.text,arguments:[f.command]}:void 0,u.show()})}for(let o of r.contributes?.diagnostics??[]){let a=d.languages.createDiagnosticCollection(`yscb.${o.id}`);t.subscriptions.push(a),vt.push({owner:o.owner,providerId:`diag:${o.id}`,col:a}),C.register(`diag:${o.id}`,async()=>{if(v.getState()==="ONLINE")try{V.recordSelfDispatch();let u=await v.callTask(o.provider_task,{},{priority:"background",allowConditional:!1}),f=ye(u),h=We(f,"data")??f;if(!pe(o.owner)&&F.has(o.owner)){a.clear();return}if(a.clear(),!h||!Array.isArray(h.items))return;let m=new Map,P=new Map;for(let x of h.items){let y=P.get(x.file_uri);if(y===void 0){try{y=oe(x.file_uri,_,!0).realPath}catch(ke){e.appendLine(`[diag:${o.id}] Skipped invalid URI '${x.file_uri}': ${ke instanceof Error?ke.message:String(ke)}`),y=null}P.set(x.file_uri,y)}if(y===null)continue;let S=Math.max(0,(x.line??1)-1),I=Math.max(0,(x.column??1)-1),z=x.severity==="warning"?d.DiagnosticSeverity.Warning:x.severity==="info"?d.DiagnosticSeverity.Information:d.DiagnosticSeverity.Error,te=new d.Diagnostic(new d.Range(S,I,S,I+1),x.message,z);te.code=x.code;let xe=m.get(y)??[];xe.push(te),m.set(y,xe)}for(let[x,y]of m.entries())a.set(d.Uri.file(x),y)}catch(u){e.appendLine(`[diag:${o.id}] ${u instanceof Error?u.message:String(u)}`)}})}Te=()=>{let o=new Set;for(let a of He){let u=!pe(a.owner)&&F.has(a.owner);o.has(a.owner)||(o.add(a.owner),d.commands.executeCommand("setContext",`yscb.hidden.${a.owner}`,u)),C.setSuspended(a.viewId,u),u&&(a.resetDedup(),a.clearView())}for(let a of yt){let u=!pe(a.owner)&&F.has(a.owner);C.setSuspended(a.providerId,u),u&&a.item.hide()}for(let a of vt){let u=!pe(a.owner)&&F.has(a.owner);C.setSuspended(a.providerId,u),u&&a.col.clear()}xt()};let to=(o,a)=>{let u=o?.action_args?.[a?"hide_module":"unhide_module"]?.module??(o?.id?.startsWith("mod:")?o.id.slice(4):void 0);if(!u||pe(u))return;let f;try{f=$o(Array.from(F),u,a)}catch(m){d.window.showErrorMessage(m instanceof Error?m.message:String(m));return}F=new Set(f),Te();let h=++Be;ge+=1,Gt=Gt.then(async()=>{h===Be&&(await Wt({modId:"vscode-support",key:"hidden_modules",typedValue:f,local:!0,isSecret:!1,rpc:v,headless:B}),Pe=new Set(f))}).catch(m=>{h===Be&&(F=new Set(Pe),Te()),d.window.showErrorMessage(m instanceof Error?m.message:String(m))}).finally(()=>{ge=Math.max(0,ge-1)})},St=async o=>{let a=It(w,o);if(!a){d.window.showInformationMessage(`No .jsonl log file found yet under cache://logs/${o}/.`);return}await Ye({kind:"open_file",target_uri:a})},Oe=null,en=()=>{if(Oe){Oe.show(!1);return}let o="\x1B[36myscb>\x1B[0m ",a=new d.EventEmitter,u=new at(w),f=new it,h=[],m=0,P="",x=!1,y=null,S=[],I=null,z=null,te=!1,xe=()=>{a.fire(`\r\x1B[2K${o}${P}`)},ke=A=>{if(!f.isSelfPid(A.pid)&&!(!x&&A.caller_mode==="event")){if(y){S.push(A);return}a.fire(`\r\x1B[2K${Ot(A)}${o}${P}`)}},L=()=>{if(S.length===0)return;let A=S;S=[];for(let T of A)!f.isSelfPid(T.pid)&&(x||T.caller_mode!=="event")&&a.fire(Ot(T))},D=()=>{if(!te){f.prune();for(let A of u.pollNewRecords())ke(A)}},ne=A=>{let T=A.trim();if(a.fire(`\r
`),!T){a.fire(o);return}if((h.length===0||h[h.length-1]!==T)&&(h.push(T),h.length>100&&h.shift()),m=h.length,T==="clear"||T===":clear"){a.fire(`\x1B[2J\x1B[H${o}`);return}if(T===":events"){x=!x,a.fire(`\x1B[90mBackground [EVENT] logs: ${x?"ON":"OFF"}\x1B[0m\r
${o}`);return}if(T===":help"){a.fire(["\x1B[1mYSCB Console Commands:\x1B[0m",`  <mod> <cmd> [args...]   Run any yscb command directly (e.g. 'aw plan status', 'ast grep "foo"')`,"  :events                 Toggle background [EVENT] activity lines (currently "+(x?"ON":"OFF")+")","  clear / :clear / Ctrl+L Clear screen","  Ctrl+C                  Cancel running command or clear line",""].join(`\r
`)+o);return}let O=_o(T);if(O.error){a.fire(`\x1B[31m${O.error}\x1B[0m\r
${o}`);return}if(O.argv.length===0){a.fire(o);return}let re;try{re=R()}catch(G){a.fire(`\x1B[31m${G instanceof Error?G.message:String(G)}\x1B[0m\r
${o}`);return}let Fe=Tt(process.env,r.agent_env_prefixes??[]);Fe.TERM="xterm-256color";let le=Go.spawn(re.executable,[...re.launcherFlags,N,...O.argv],{cwd:k,shell:!1,windowsHide:!0,env:Fe,stdio:["ignore","pipe","pipe"]});y=le,f.trackStart(le.pid);let Ve=new Ut.StringDecoder("utf8"),ao=new Ut.StringDecoder("utf8"),Qe=G=>{!te&&G&&a.fire(G.replace(/\r?\n/g,`\r
`))};le.stdout?.on("data",G=>Qe(Ve.write(G))),le.stderr?.on("data",G=>Qe(ao.write(G)));let co=(G,lo)=>{if(y===le){if(f.trackExit(le.pid),te){y=null;return}Qe(Ve.end()),Qe(ao.end()),lo?a.fire(`\x1B[31m${lo}\x1B[0m\r
`):G&&G!==0&&a.fire(`\x1B[90m[exit ${G}]\x1B[0m\r
`);try{D()}finally{y=null}L(),a.fire(o)}};le.on("error",G=>co(1,`Spawn error: ${G.message}`)),le.on("close",G=>co(G))},ee={onDidWrite:a.event,open:()=>{u.seedToCurrentEof();let A=j.join(w,".cache","logs","perf");I=d.workspace.createFileSystemWatcher(new d.RelativePattern(A,"*.jsonl")),I.onDidCreate(D),I.onDidChange(D),z=setInterval(D,500),a.fire(`\x1B[1mYS-Codebase Console & Live Activity Stream\x1B[0m \x1B[90m(type '<mod> <cmd>' or ':help')\x1B[0m\r
${o}`)},close:()=>{te=!0,z&&clearInterval(z),z=null,I?.dispose(),I=null,y&&(y.kill(),y=null),a.dispose(),Oe=null},handleInput:A=>{if(y){A===""&&(a.fire(`^C\r
`),y.kill("SIGINT"));return}if(A==="\r"){let T=P;P="",ne(T)}else if(A==="")P="",a.fire(`^C\r
${o}`);else if(A==="\f")a.fire(`\x1B[2J\x1B[H${o}${P}`);else if(A===""||A==="\b"){let T=Array.from(P);T.length>0&&(T.pop(),P=T.join(""),xe())}else if(A==="\x1B[A")h.length>0&&m>0&&(m-=1,P=h[m],xe());else if(A==="\x1B[B")m<h.length-1?(m+=1,P=h[m]):(m=h.length,P=""),xe();else if(!A.startsWith("\x1B")){let T=A.replace(/[\r\n\x00-\x1f\x7f]/g,"");T&&(P+=T,a.fire(T))}}};Oe=d.window.createTerminal({name:"YSCB Console",pty:ee}),Oe.show(!1)};t.subscriptions.push({dispose:()=>Oe?.dispose()}),t.subscriptions.push(d.commands.registerCommand("yscb.startDaemon",async()=>{if(!J){J="starting",we();try{await B.run(["--json","daemon","start"],!1),v.tryConnectFromDisk(!0)}catch(o){d.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{J=null,we()}}}),d.commands.registerCommand("yscb.reloadDaemon",async()=>{if(!(v.getState()!=="ONLINE"||J)){J="reloading",we();try{let o=await v.sendControl("control_reload",{modules:[]});if(o.ok===!1){let a=typeof o.message=="string"?o.message:typeof o.error=="string"?o.error:typeof o.error?.message=="string"?String(o.error.message):"Daemon reload rejected.";throw new Error(a)}}catch(o){d.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{J=null,we(),C.triggerNow("builtin:daemon")}}}),d.commands.registerCommand("yscb.stopDaemon",async()=>{if(!(v.getState()!=="ONLINE"||J)){J="stopping",we();try{let o=await v.sendControl("control_stop",{force:!1});if(o.ok===!1){let a=typeof o.message=="string"?o.message:typeof o.error=="string"?o.error:typeof o.error?.message=="string"?String(o.error.message):"Daemon stop rejected.";throw new Error(a)}}catch(o){d.window.showErrorMessage(o instanceof Error?o.message:String(o))}finally{J=null,we()}}}),d.commands.registerCommand("yscb.refreshAll",()=>{v.tryConnectFromDisk(!0),Xe()}),d.commands.registerCommand("yscb.openConfigGui",async()=>{let o=await d.window.showInputBox({prompt:"Module ID to configure",value:"core"});o&&o.trim()&&await Ht(o.trim())}),d.commands.registerCommand("yscb.openConsole",en),d.commands.registerCommand("yscb.syncWorkspace",()=>ze("vscode.sync",["vscode","sync"])),d.commands.registerCommand("yscb.openLatestDaemonLog",()=>St("daemon")),d.commands.registerCommand("yscb.hideModule",o=>to(o,!0)),d.commands.registerCommand("yscb.unhideModule",o=>to(o,!1)),d.commands.registerCommand("yscb.node.openInEditor",o=>{let a=Q(o);return De("open_file",ue(a)?.uri,a?.command?.line)}),d.commands.registerCommand("yscb.node.openPreview",o=>De("open_preview",ue(Q(o))?.uri)),d.commands.registerCommand("yscb.node.openPreviewSide",o=>De("open_preview_side",ue(Q(o))?.uri)),d.commands.registerCommand("yscb.node.revealInExplorer",o=>De("reveal_in_explorer",ue(Q(o))?.uri)),d.commands.registerCommand("yscb.node.copyRelativePath",o=>De("copy_relative_path",ue(Q(o))?.uri)),d.commands.registerCommand("yscb.node.copyPath",o=>De("copy_path",ue(Q(o))?.uri)),d.commands.registerCommand("yscb.daemonStatusBarMenu",async()=>{let o=v.getState()==="ONLINE",a=[{label:"$(dashboard) Focus Daemon & Runtime View",description:"Open YS-Codebase sidebar",action:"focus"},...o?[{label:"$(refresh) Reload Daemon",description:"Gracefully reload workspace modules",action:"reload"},{label:"$(debug-stop) Stop Daemon",description:"Shut down workspace daemon",action:"stop"}]:[{label:"$(play) Start Daemon",description:"Wake workspace daemon",action:"start"}],{label:"$(sync) Refresh All Views",description:"Re-query daemon and active views",action:"refresh"},{label:"$(output) Open Latest Daemon Log",description:"cache://logs/daemon/*.jsonl",action:"daemon_log"},{label:"$(graph-line) Open Latest Perf Trace",description:"cache://logs/perf/*.jsonl",action:"perf_log"}],u=await d.window.showQuickPick(a,{placeHolder:`YS-Codebase Daemon (${v.getState()})`});u&&(u.action==="focus"?await d.commands.executeCommand("workbench.view.extension.yscb-explorer"):u.action==="start"?await d.commands.executeCommand("yscb.startDaemon"):u.action==="reload"?await d.commands.executeCommand("yscb.reloadDaemon"):u.action==="stop"?await d.commands.executeCommand("yscb.stopDaemon"):u.action==="refresh"?await d.commands.executeCommand("yscb.refreshAll"):u.action==="daemon_log"?await St("daemon"):u.action==="perf_log"&&await St("perf"))}));let Ke=d.workspace.createFileSystemWatcher(new d.RelativePattern(j.dirname(M),"daemon.json")),Ct=()=>v.tryConnectFromDisk();Ke.onDidCreate(Ct),Ke.onDidChange(Ct),Ke.onDidDelete(Ct),t.subscriptions.push(Ke);let oo=(o,a)=>{if(o.size!==a.size)return!1;for(let u of o)if(!a.has(u))return!1;return!0},Et=d.workspace.createFileSystemWatcher(new d.RelativePattern(n,"yscb-workspace.json")),no=()=>{W.invalidate(),bt.invalidate();let o=Re(s);if(ge===0&&o&&Array.isArray(o.hidden_modules)){let a=new Set(o.hidden_modules.filter(u=>typeof u=="string"));Pe=new Set(a),oo(F,a)||(F=a,Te())}b(o)};Et.onDidCreate(no),Et.onDidChange(no),t.subscriptions.push(Et);let tn=j.join(g,".vscode","schemas","config"),Nt=d.workspace.createFileSystemWatcher(new d.RelativePattern(tn,"*.schema.json"));Nt.onDidCreate(()=>xt()),Nt.onDidDelete(()=>xt()),t.subscriptions.push(Nt);let ro=new Map,Pt=(o,a)=>{for(let u of a??[]){let f=ro.get(u);if(f){f.add(o);continue}f=new Set([o]),ro.set(u,f);let h=u.includes(".cache"),m=h?bo(u,w):null,P=m?new d.RelativePattern(m.baseDir,m.pattern):new d.RelativePattern(i,u),x=d.workspace.createFileSystemWatcher(P),y=S=>{let I=j.relative(g,S.fsPath).replace(/\\/g,"/");if(!To(I,r.yscb_root_rel,h))for(let z of f)C.scheduleDebounced(z)};x.onDidCreate(y),x.onDidChange(y),x.onDidDelete(y),t.subscriptions.push(x)}};for(let o of r.contributes?.views??[])Pt(o.view_id,o.watch_globs);for(let o of r.contributes?.status_bar??[])Pt(`sb:${o.id}`,o.watch_globs);for(let o of r.contributes?.diagnostics??[])Pt(`diag:${o.id}`,o.watch_globs);let so=[],io=(o,a,u)=>{if(!u)return;let f={owner:o,providerId:a,uri:u,lastStat:lt(u,_)};so.push(f);try{let h=oe(u,_,!0),m=d.workspace.createFileSystemWatcher(new d.RelativePattern(j.dirname(h.realPath),j.basename(h.realPath))),P=()=>{f.lastStat=lt(u,_),C.scheduleDebounced(a)};m.onDidCreate(P),m.onDidChange(P),m.onDidDelete(P),t.subscriptions.push(m)}catch{}};for(let o of r.contributes?.views??[])io(o.owner,o.view_id,o.offline_snapshot_uri);for(let o of r.contributes?.status_bar??[])io(o.owner,`sb:${o.id}`,o.offline_snapshot_uri);kt=()=>{for(let o of r.contributes?.views??[])C.triggerNow(o.view_id);for(let o of r.contributes?.status_bar??[])C.triggerNow(`sb:${o.id}`);for(let o of r.contributes?.diagnostics??[])C.triggerNow(`diag:${o.id}`)};let Xe=()=>{C.triggerNow("builtin:daemon"),kt()},on=async()=>{if(ge>0||v.getState()!=="ONLINE")return;let o=Be;try{V.recordSelfDispatch();let a=await v.callTask("core.config.get",{module:"vscode-support",key:"hidden_modules"},{priority:"background",allowConditional:!1});if(ge>0||Be!==o)return;let u=ye(a),f=We(u,"data")?.value;if(Array.isArray(f)){let h=new Set(f.filter(m=>typeof m=="string"));Pe=new Set(h),oo(F,h)||(F=h,Te())}}catch{}};v.onStateChange(()=>{let o=v.getState();if((J==="starting"&&o==="ONLINE"||J==="stopping"&&o==="SLEEPING")&&(J=null),o==="CONNECTING"){we();return}o==="ONLINE"&&on(),Xe()}),t.subscriptions.push(d.window.onDidChangeWindowState(o=>{o.focused&&(v.tryConnectFromDisk(!1),Xe())}));let nn=Math.max(500,Math.min(3e4,r.status_poll_ms||2e3)),$e=0,rn=setInterval(()=>{let o=v.getState(),a=d.window.state.focused;if(o==="ONLINE"){a?($e=0,C.triggerNow("builtin:daemon")):($e+=1,$e%2===0&&C.triggerNow("builtin:daemon"));return}if(o==="SLEEPING"){if(a)$e=0;else if($e+=1,$e%3!==0)return;v.tryConnectFromDisk(!1);for(let u of so){if(!pe(u.owner)&&F.has(u.owner))continue;let f=lt(u.uri,_);f!==u.lastStat&&(u.lastStat=f,C.triggerNow(u.providerId))}}},nn);t.subscriptions.push({dispose:()=>clearInterval(rn)}),Te(),He.some(o=>o.includeGitChanges)&&qo(),v.tryConnectFromDisk(),Xe()}function Ln(){}0&&(module.exports={activate,deactivate});
