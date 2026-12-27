"use strict";var uo=Object.create;var tt=Object.defineProperty;var po=Object.getOwnPropertyDescriptor;var fo=Object.getOwnPropertyNames;var mo=Object.getPrototypeOf,ho=Object.prototype.hasOwnProperty;var go=(t,e)=>{for(var o in e)tt(t,o,{get:e[o],enumerable:!0})},gn=(t,e,o,s)=>{if(e&&typeof e=="object"||typeof e=="function")for(let r of fo(e))!ho.call(t,r)&&r!==o&&tt(t,r,{get:()=>e[r],enumerable:!(s=po(e,r))||s.enumerable});return t};var q=(t,e,o)=>(o=t!=null?uo(mo(t)):{},gn(e||!t||!t.__esModule?tt(o,"default",{value:t,enumerable:!0}):o,t)),bo=t=>gn(tt({},"__esModule",{value:!0}),t);var Jo={};go(Jo,{activate:()=>Vo,deactivate:()=>Wo});module.exports=bo(Jo);var Kn=q(require("node:child_process")),Xn=q(require("node:crypto")),me=q(require("node:fs")),j=q(require("node:path")),Gt=require("node:string_decoder"),d=q(require("vscode"));var En=q(require("node:crypto")),Ie=q(require("node:fs")),Nn=q(require("node:net"));var rt=q(require("node:child_process")),Q=q(require("node:fs")),st=q(require("node:path")),yo=["YSCB_CALLER_MODE","ANTIGRAVITY_AGENT","ANTIGRAVITY_CONVERSATION_ID","ANTIGRAVITY_TRAJECTORY_ID","ANTIGRAVITY_SESSION","AGY_AGENT","AGY_SESSION","CLAUDECODE","CLAUDE_CODE_ENTRYPOINT","CLAUDE_CODE_SESSION_ID","CLAUDE_CODE_SSE_PORT","CODEX_SANDBOX","CODEX_THREAD_ID","CODEX_CI","GEMINI_CLI","CURSOR_AGENT","OPENCODE","AIDER_SESSION","WINDSURF_AGENT"],vo=["CI","GITHUB_ACTIONS","GITLAB_CI","TF_BUILD","BUILDKITE","CIRCLECI","TRAVIS","JENKINS_URL","BITBUCKET_BUILD_NUMBER"],yn=new Set([...yo,...vo]);function re(t=process.platform){return t==="win32"?st.win32:st.posix}function Ee(t,e=process.platform){let s=re(e).resolve(t);return e==="win32"?s.replace(/[.\s]+$/,"").toLowerCase():s}function we(t,e,o=process.platform){let s=re(o),r=s.relative(Ee(t,o),Ee(e,o));return r===""||!r.startsWith("..")&&!s.isAbsolute(r)}function bn(t,e){let o=e.platform??process.platform,s=re(o),r=Ee(t,o),a=s.join(e.realYscbRoot,"config.local");if(we(a,r,o))return!0;let l=Ee(s.join(e.realHostDir,"yscb.config.local.json"),o);if(r===l)return!0;let c=Ee(s.join(e.realYscbRoot,".cache","daemon","daemon.json"),o);if(r===c)return!0;let p=r.replace(/\\/g,"/").toLowerCase(),b=p.slice(p.lastIndexOf("/")+1);return!!(p.endsWith("/.git/config")||p===".git/config"||b===".env"||b.startsWith(".env.")||b.endsWith(".pem")||b.endsWith(".key")||b.endsWith(".p12"))}function wo(t,e,o){let s=re(o),r=[],a=s.resolve(t);for(;;)try{if(Q.lstatSync(a).isSymbolicLink()){let b;try{b=Q.realpathSync.native(a)}catch{throw new Error("ACCESS_DENIED: dangling symlink rejected.")}if(!e.some(g=>we(g,b,o)))throw new Error("ACCESS_DENIED: symlink target escapes allowed workspace roots.");a=b}let c=Q.realpathSync.native(a);if(!e.some(b=>we(b,c,o)))throw new Error("ACCESS_DENIED: resolved path escapes allowed workspace roots.");return r.length===0?{realPath:c,exists:!0}:{realPath:s.join(c,...r.reverse()),exists:!1}}catch(l){let c=l?.code;if(c==="ENOENT"){let p=s.dirname(a);if(p===a)throw new Error("ACCESS_DENIED: unable to resolve workspace path root.");r.push(s.basename(a)),a=p;continue}throw l instanceof Error&&l.message.startsWith("ACCESS_DENIED")?l:new Error(`ACCESS_DENIED: failed to stat path (${c??"error"}).`)}}function se(t,e,o=!1){let s=e.platform??process.platform,r=re(s);if(typeof t!="string")throw new Error("ACCESS_DENIED: URI must be a string.");let a=t.indexOf("://");if(a<=0)throw new Error(`ACCESS_DENIED: malformed SemanticUri '${t}'.`);let l=t.slice(0,a),c=t.slice(a+3);if(c.startsWith("@/")||c==="@")throw new Error(`ACCESS_DENIED: unbound module placeholder in URI '${t}'.`);if(/[\x00-\x1f\x7f]/.test(c)||c.includes("\\")||c.includes(":")||c.startsWith("/"))throw new Error(`ACCESS_DENIED: forbidden character or prefix in URI '${t}'.`);let p=c===""?[]:c.split("/");for(let R of p){if(R===""||R==="."||R==="..")throw new Error(`ACCESS_DENIED: forbidden path segment in URI '${t}'.`);if(s==="win32"&&/[.\s]$/.test(R))throw new Error(`ACCESS_DENIED: trailing dot or space in Windows URI segment '${R}'.`)}let b=Object.prototype.hasOwnProperty.call(e.uriMounts,l)?e.uriMounts[l]:void 0;if(typeof b!="string")throw new Error(`ACCESS_DENIED: URI scheme '${l}://' is not exported in uri_mounts.`);let g=[e.realProjectRoot,e.realHostDir,e.realYscbRoot],k=r.resolve(e.realProjectRoot,b),v=wo(k,g,s),E=v.realPath,O=E,S=v.exists;for(let R=0;R<p.length;R+=1){let F=p[R],y=r.join(O,F);if(!S){O=y;continue}try{if(Q.lstatSync(y).isSymbolicLink()){let H=Q.realpathSync.native(y);if(!we(E,H,s)||!g.some(ee=>we(ee,H,s)))throw new Error(`ACCESS_DENIED: symlink '${F}' escapes mount boundary.`);O=H}else O=s==="linux"?y:Q.realpathSync.native(y)}catch(_){let H=_?.code;if(H==="ENOENT"){let ee=!1;try{Q.lstatSync(y).isSymbolicLink()&&(ee=!0)}catch{ee=!1}if(ee)throw new Error(`ACCESS_DENIED: dangling symlink '${F}' rejected.`);S=!1,O=y;continue}throw _ instanceof Error&&_.message.startsWith("ACCESS_DENIED")?_:new Error(`ACCESS_DENIED: path verification failed (${H??"error"}).`)}}let W=p.length>0?r.join(E,...p):E;if(!we(E,O,s)||!g.some(R=>we(R,O,s))||bn(W,e)||bn(O,e))throw new Error(`ACCESS_DENIED: target '${t}' violates workspace boundary or secret denylist.`);return{realPath:O,exists:S,relPath:c}}function vn(t,e){let o=t.toUpperCase();return yn.has(o)?!0:e.some(s=>s.length>0&&o.startsWith(s))}function Dt(t=process.env,e=[]){let o=e.map(r=>r.toUpperCase()).filter(Boolean),s={...t};for(let r of Object.keys(s))vn(r,o)&&delete s[r];return s}function wn(t=process.env,e={},o=[]){let s=o.map(l=>l.toUpperCase()).filter(Boolean),r={};for(let l of yn)r[l]=null;for(let l of[...Object.keys(t),...Object.keys(e)])vn(l,s)&&(r[l]=null),l.toUpperCase()==="TERM"&&l!=="TERM"&&(r[l]=null);let a=t.TERM;return r.TERM=!a||a.trim().toLowerCase()==="dumb"?"xterm-256color":a,r}var nt=class{cached=null;cacheKey="";invalidate(){this.cached=null,this.cacheKey=""}resolve(e,o,s="",r=process.platform,a=xo){let l=`${r}|${e}|${o}|${s}`;if(this.cached&&this.cacheKey===l)return this.cached;let c=re(r),p=[];o&&c.isAbsolute(o)&&p.push({executable:o,launcherFlags:[]});let b=r==="win32"?c.join(e,".venv","Scripts","python.exe"):c.join(e,".venv","bin","python");p.push({executable:b,launcherFlags:[]}),s&&s.trim()&&p.push({executable:s.trim(),launcherFlags:[]}),r==="win32"?(p.push({executable:"python.exe",launcherFlags:[]}),p.push({executable:"py.exe",launcherFlags:["-3"]})):(p.push({executable:"python3",launcherFlags:[]}),p.push({executable:"python",launcherFlags:[]}));for(let g of p)if(a(g.executable,g.launcherFlags))return this.cached=g,this.cacheKey=l,g;throw new Error("No executable Python 3.11+ interpreter found for current OS/container.")}};function xo(t,e){try{return rt.execFileSync(t,[...e,"-c","import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"],{shell:!1,windowsHide:!0,timeout:1500,stdio:"ignore"}),!0}catch{return!1}}function it(t,e={},o){let s;if(Array.isArray(o?.cli_command_path)&&o.cli_command_path.length>0)s=o.cli_command_path.map(a=>String(a));else{let a=t.split(".").filter(Boolean);s=a[0]==="core"&&a.length>1?a.slice(1):a}let r=new Set;if(Array.isArray(o?.cli_positional_fields)){for(let a of o.cli_positional_fields)if(Object.prototype.hasOwnProperty.call(e,a)){let l=e[a];if(Array.isArray(l)){for(let c of l)c!=null&&s.push(typeof c=="string"?c:JSON.stringify(c));r.add(a)}else l!=null&&(s.push(typeof l=="string"?l:JSON.stringify(l)),r.add(a))}}for(let[a,l]of Object.entries(e)){if(r.has(a))continue;let c=`--${a.replace(/_/g,"-")}`;typeof l=="boolean"?l&&s.push(c):l!=null&&s.push(c,typeof l=="string"?l:JSON.stringify(l))}return s}function ko(t,e=!1){if(e)throw new Error("SECURITY_BLOCKED: secret values are strictly forbidden in CLI argv.");for(let o of t)if(typeof o!="string"||o.includes("\0"))throw new Error("SECURITY_BLOCKED: CLI argument contains forbidden NUL byte.")}async function xn(t){ko(t.argv,t.isSecret===!0);let e=[...t.launcherFlags,t.realYscbEntryPath,...t.argv];return new Promise((o,s)=>{rt.execFile(t.pythonExe,e,{cwd:t.realHostDir,shell:!1,windowsHide:!0,env:Dt(process.env,t.agentEnvPrefixes),timeout:t.timeoutMs??15e3,maxBuffer:4*1024*1024},(r,a,l)=>{if(r){let c=new Error(`Headless yscb invocation failed (code=${String(r.code??"err")}).`);s(c);return}o({stdout:String(a),stderr:String(l)})})})}var _o=/^[a-z][a-z0-9_-]{0,63}$/,ot=class{constructor(e,o=process.platform){this.platform=o;this.modulesRoot=re(o).join(e,".modules")}modulesRoot;cache=new Map;invalidate(){this.cache.clear()}lookup(e){let o=e.indexOf(".");if(o<=0)return;let s=e.slice(0,o);return _o.test(s)?this.loadModuleTasks(s)?.get(e):void 0}loadModuleTasks(e){let s=re(this.platform).join(this.modulesRoot,e,"tasks.index.json");try{let r=Q.lstatSync(s);if(!r.isFile()||r.isSymbolicLink())return null;let a=Q.realpathSync.native(this.modulesRoot),l=Q.realpathSync.native(s);if(!we(a,l,this.platform))return null;let c=this.cache.get(e);if(c&&c.mtimeMs===r.mtimeMs&&c.size===r.size)return c.tasks;let p=JSON.parse(Q.readFileSync(l,"utf8")),b=Array.isArray(p?.tasks)?p.tasks:[],g=new Map;for(let k of b){if(!k||typeof k!="object"||Array.isArray(k))continue;let v=k,E=typeof v.task_id=="string"?v.task_id:"";if(!E)continue;let O={};if(Array.isArray(v.command_path)&&v.command_path.length>0&&v.command_path.every(S=>typeof S=="string"&&S.length>0)&&(O.cli_command_path=e==="core"?[...v.command_path]:[e,...v.command_path]),Array.isArray(v.args)){let S=[];for(let W of v.args)if(W&&typeof W=="object"&&!Array.isArray(W)){let R=W.field;typeof R=="string"&&R.length>0&&S.push(R)}S.length>0&&(O.cli_positional_fields=S)}g.set(E,O)}return this.cache.set(e,{mtimeMs:r.mtimeMs,size:r.size,tasks:g}),g}catch{return null}}};function kn(t,e,o=process.platform){let s=t.replace(/\\/g,"/"),r=/(?:^|\/)\.cache\/(.+)$/.exec(s);if(!r)return null;let a=r[1].split("/");if(a.length===0)return null;for(let b of a)if(!b||b==="."||b===".."||b.includes(":")||/[\x00-\x1f\x7f]/.test(b))return null;let l=re(o),c=l.join(e,".cache"),p=0;for(;p<a.length-1&&!/[*?[\]{}]/.test(a[p]);)p+=1;if(p>0){let b=l.join(c,...a.slice(0,p));if(!we(c,b,o))return null;try{let g=Q.lstatSync(b);if(g.isDirectory()&&!g.isSymbolicLink())return{baseDir:b,pattern:a.slice(p).join("/")}}catch{}}return{baseDir:c,pattern:a.join("/")}}var _n=2,Rt=64*1024*1024,So=2e3,Sn=[250,600,1200];function At(t){let e={kind:t.kind,stream_id:t.stream_id,payload:t.payload};t.meta&&Object.keys(t.meta).length>0&&(e.meta=t.meta);let o=Buffer.from(JSON.stringify(e),"utf8");if(o.length>Rt)throw new Error(`RPC frame exceeds ${Rt} bytes.`);let s=Buffer.allocUnsafe(4);return s.writeUInt32BE(o.length,0),Buffer.concat([s,o])}function Co(t,e,o=process.platform){let s=re(o);if(typeof t!="string"||!s.isAbsolute(t))return!1;try{let r=Ie.realpathSync.native(t);return Ee(r,o)===Ee(e,o)}catch{return!1}}function Cn(t,e,o=process.platform){try{let s=Ie.readFileSync(t,"utf8"),r=JSON.parse(s);return typeof r.pid!="number"||typeof r.host!="string"||typeof r.port!="number"||!Number.isInteger(r.port)||r.port<1||r.port>65535||typeof r.boot_id!="string"||typeof r.auth_token!="string"||typeof r.workspace_root!="string"||!Co(r.workspace_root,e,o)?null:r}catch{return null}}var at=class{constructor(e,o,s,r=()=>{},a=process.platform){this.endpointPath=e;this.realYscbRoot=o;this.realHostDir=s;this.logFn=r;this.platform=a}state="SLEEPING";connectionEpoch=0;socket=null;currentBootId=null;currentPort=null;staleBootId=null;staleEndpointMtimeMs=null;bootRetryBootId=null;bootRetryCount=0;retryTimer=null;nextStreamId=1;recvBuffer=Buffer.alloc(0);pendingControls=new Map;pendingCalls=new Map;onlineWaiters=[];stateListeners=[];getState(){return this.state}getEpoch(){return this.connectionEpoch}onStateChange(e){return this.stateListeners.push(e),()=>{this.stateListeners=this.stateListeners.filter(o=>o!==e)}}setState(e){if(this.state!==e){if(this.state=e,e==="ONLINE"){let o=this.onlineWaiters.splice(0);for(let s of o)clearTimeout(s.timer),s.resolve()}for(let o of this.stateListeners)try{o(e)}catch{}}}rejectAllPending(e){for(let[o,s]of this.pendingControls.entries())clearTimeout(s.timer),this.pendingControls.delete(o),s.reject(new Error(e));for(let[o,s]of this.pendingCalls.entries())clearTimeout(s.timer),this.pendingCalls.delete(o),s.reject(new Error(`${e} (task=${s.taskId}, stream=${o})`));if(this.state==="STOPPING"){let o=this.onlineWaiters.splice(0);for(let s of o)clearTimeout(s.timer),s.reject(new Error(e))}}allocateStreamId(){let e=0;for(;this.pendingCalls.has(this.nextStreamId)||this.nextStreamId>2147483645;)if(this.nextStreamId=this.nextStreamId>=2147483645?1:this.nextStreamId+2,e+=1,e>1e5)throw new Error("RPC stream_id space exhausted.");let o=this.nextStreamId;return this.nextStreamId=o>=2147483645?1:o+2,o}clearRetryTimer(){this.retryTimer!==null&&(clearTimeout(this.retryTimer),this.retryTimer=null)}readEndpointMtimeMs(){try{return Ie.statSync(this.endpointPath).mtimeMs}catch{return null}}tryConnectFromDisk(e=!1){if(this.state==="STOPPING")return;e&&(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0);let o=Cn(this.endpointPath,this.realYscbRoot,this.platform);if(!o){if(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.state==="SLEEPING")return;this.disconnectToSleeping("DAEMON_GONE");return}if(!e&&this.staleBootId!==null&&o.boot_id===this.staleBootId){let s=this.readEndpointMtimeMs();if(s===null||s===this.staleEndpointMtimeMs)return;this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0}(this.state==="ONLINE"||this.state==="CONNECTING")&&this.currentBootId===o.boot_id||(this.bootRetryBootId!==o.boot_id&&(this.bootRetryBootId=o.boot_id,this.bootRetryCount=0),this.connectEndpoint(o))}connectEndpoint(e){let o=this.currentBootId;this.connectionEpoch+=1;let s=this.connectionEpoch;if(this.socket){let c=this.socket;this.socket=null,c.removeAllListeners(),c.destroy()}this.recvBuffer=Buffer.alloc(0),o!==null&&o!==e.boot_id?this.rejectAllPending("DAEMON_RESTARTED"):this.rejectAllPending("RPC_RECONNECTING"),this.currentBootId=e.boot_id,this.currentPort=e.port,this.staleBootId=null,this.setState("CONNECTING");let r=Nn.createConnection({host:e.host,port:e.port});r.setNoDelay(!0),this.socket=r;let a=setTimeout(()=>{s!==this.connectionEpoch||this.state!=="CONNECTING"||(this.logFn(`RPC handshake timeout (boot=${e.boot_id.slice(0,8)}).`),this.staleBootId=e.boot_id,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.disconnectToSleeping("HANDSHAKE_TIMEOUT"))},So),l=c=>{if(clearTimeout(a),s!==this.connectionEpoch)return;let p=this.currentBootId,b=this.currentPort;this.socket===r&&(this.socket=null),r.removeAllListeners(),r.destroy(),this.recvBuffer=Buffer.alloc(0),this.rejectAllPending(c);let g=this.state==="CONNECTING",k=Cn(this.endpointPath,this.realYscbRoot,this.platform);if(!k){this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.currentBootId=null,this.currentPort=null,this.setState("SLEEPING");return}if(k.boot_id===p&&k.port===b){if(this.currentBootId=null,this.currentPort=null,g&&c==="RPC_TRANSPORT_ERROR"&&p!==null&&this.bootRetryCount<Sn.length){let v=Sn[this.bootRetryCount];this.bootRetryBootId=p,this.bootRetryCount+=1,this.setState("SLEEPING"),this.clearRetryTimer(),this.retryTimer=setTimeout(()=>{this.retryTimer=null,this.state==="SLEEPING"&&this.tryConnectFromDisk(!1)},v);return}this.staleBootId=p,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.setState("SLEEPING");return}this.bootRetryBootId=k.boot_id,this.bootRetryCount=0,this.connectEndpoint(k)};r.on("connect",()=>{if(s!==this.connectionEpoch)return;let c=At({kind:"hello",stream_id:0,payload:{protocol:_n,auth_token:e.auth_token,boot_id:e.boot_id,workspace_root:this.realYscbRoot}});r.write(c)}),r.on("data",c=>{s===this.connectionEpoch&&(this.recvBuffer=this.recvBuffer.length===0?c:Buffer.concat([this.recvBuffer,c]),this.drainFrames(s,e.boot_id,a))}),r.on("error",()=>l("RPC_TRANSPORT_ERROR")),r.on("close",()=>l("RPC_TRANSPORT_CLOSED"))}drainFrames(e,o,s){for(;this.recvBuffer.length>=4;){let r=this.recvBuffer.readUInt32BE(0);if(r>Rt){this.disconnectToSleeping("FRAME_TOO_LARGE");return}if(this.recvBuffer.length<4+r)return;let a=this.recvBuffer.subarray(4,4+r).toString("utf8");this.recvBuffer=this.recvBuffer.length===4+r?Buffer.alloc(0):this.recvBuffer.subarray(4+r);let l;try{l=JSON.parse(a)}catch{this.disconnectToSleeping("FRAME_JSON_INVALID");return}if(e!==this.connectionEpoch)return;this.handleInboundFrame(l,o,s)}}handleInboundFrame(e,o,s){if(e.kind==="hello_ack"&&e.stream_id===0){clearTimeout(s),e.payload?.ok===!0&&e.payload?.protocol===_n&&e.payload?.boot_id===o?(this.clearRetryTimer(),this.staleBootId=null,this.staleEndpointMtimeMs=null,this.bootRetryBootId=null,this.bootRetryCount=0,this.setState("ONLINE")):(this.staleBootId=o,this.staleEndpointMtimeMs=this.readEndpointMtimeMs(),this.disconnectToSleeping("HELLO_REJECTED"));return}if(e.kind==="control_ack"&&e.stream_id===0){let r=typeof e.meta?.req_id=="string"?e.meta.req_id:"",a=this.pendingControls.get(r);a&&(clearTimeout(a.timer),this.pendingControls.delete(r),a.resolve(e.payload??{}));return}if(e.kind==="call_result"&&e.stream_id>0){let r=this.pendingCalls.get(e.stream_id);if(r){clearTimeout(r.timer),this.pendingCalls.delete(e.stream_id);let a=e.payload&&typeof e.payload=="object"?e.payload:{},l=typeof e.meta?.error_code=="string"?e.meta.error_code:"",c=typeof e.meta?.error_message=="string"?e.meta.error_message:"";a.ok!==!0&&!a.error&&(l||c)?r.resolve({...a,ok:!1,error:{code:l||"RPC_ERROR",message:c||"Daemon task rejected."}}):r.resolve(a)}}}disconnectToSleeping(e){if(this.clearRetryTimer(),this.connectionEpoch+=1,this.socket){let o=this.socket;this.socket=null,o.removeAllListeners(),o.destroy()}this.recvBuffer=Buffer.alloc(0),this.currentBootId=null,this.currentPort=null,this.rejectAllPending(e),this.state!=="STOPPING"&&this.setState("SLEEPING")}waitForOnline(e=1e4){return this.state==="ONLINE"?Promise.resolve():this.state==="STOPPING"?Promise.reject(new Error("EXTENSION_DISPOSED")):new Promise((o,s)=>{let r={resolve:o,reject:s,timer:setTimeout(()=>{this.onlineWaiters=this.onlineWaiters.filter(a=>a!==r),s(new Error(`Timed out waiting ${e}ms for daemon HELLO_ACK.`))},e)};this.onlineWaiters.push(r),this.tryConnectFromDisk(!0)})}sendControl(e,o,s=5e3){if(this.state!=="ONLINE"||!this.socket)return Promise.reject(new Error("RPC_NOT_ONLINE"));let r=En.randomBytes(12).toString("hex"),a=At({kind:e,stream_id:0,payload:o,meta:{req_id:r}});return new Promise((l,c)=>{let p=setTimeout(()=>{this.pendingControls.delete(r),c(new Error(`Control frame '${e}' timed out after ${s}ms.`))},s);this.pendingControls.set(r,{resolve:l,reject:c,timer:p}),this.socket.write(a)})}async queryStatus(e=3e3){let o=await this.sendControl("control_status",{},e);return o.ok===!0&&o.status&&typeof o.status=="object"?o.status:null}callTask(e,o,s={}){if(this.state!=="ONLINE"||!this.socket)return Promise.reject(new Error(`RPC_NOT_ONLINE (task=${e})`));let r=s.priority??"background",a=s.allowConditional??!1,l=s.timeoutMs??15e3,c=this.allocateStreamId(),p={task_id:e,raw_input:o,workspace_root:this.realYscbRoot,caller_cwd:this.realHostDir,caller_env:{},caller_surface:"sdk",priority:r,approval_scope:[],allow_conditional:a,timeout_ms:l,propagation:{},client_owns_flight_logs:!1,include_presentation:!1},b=At({kind:"call_start",stream_id:c,payload:p});return new Promise((g,k)=>{let v=setTimeout(()=>{this.pendingCalls.delete(c),this.logFn(`RPC timeout (task=${e}, stream=${c}, code=TASK_TIMEOUT).`),k(new Error(`RPC timeout (task=${e}, stream=${c}, code=TASK_TIMEOUT).`))},l);this.pendingCalls.set(c,{taskId:e,resolve:g,reject:k,timer:v}),this.socket.write(b)})}dispose(){this.setState("STOPPING"),this.disconnectToSleeping("EXTENSION_DISPOSED")}};function xe(t){if(t.ok!==!0){let e=t.error,o=typeof e?.code=="string"?e.code:"RPC_ERROR",s=typeof e?.message=="string"?e.message:"Daemon task failed.";throw new Error(`[${o}] ${s}`)}return t.raw_value}var ue=q(require("node:fs")),Ot=q(require("node:path")),Mt=2*1024*1024,Eo=3e4;function Pn(t){if(t.includes("\0"))return{argv:[],error:"Command contains forbidden NUL byte."};let e=[],o="",s=!1,r=null,a=!1;for(let l=0;l<t.length;l+=1){let c=t[l];if(a){o+=c,s=!0,a=!1;continue}if(r==="'"){c==="'"?r=null:o+=c;continue}if(r==='"'){c==='"'?r=null:c==="\\"&&l+1<t.length&&(t[l+1]==='"'||t[l+1]==="\\")?a=!0:o+=c;continue}if(c==="'"||c==='"'){r=c,s=!0;continue}if(c==="\\"&&l+1<t.length&&(t[l+1]===" "||t[l+1]==="'"||t[l+1]==='"')){a=!0,s=!0;continue}if(/\s/.test(c)){s&&(e.push(o),o="",s=!1);continue}o+=c,s=!0}return a&&(o+="\\",s=!0),r!==null?{argv:[],error:`Unclosed ${r} quote in command.`}:(s&&e.push(o),e.length>0&&e[0].toLowerCase()==="yscb"&&e.shift(),{argv:e})}function No(t){let e=t.trim();if(!e)return null;try{let o=JSON.parse(e);if(!o||typeof o!="object"||Array.isArray(o))return null;let s=typeof o.task_id=="string"?o.task_id:"";if(!s)return null;let r=Array.isArray(o.args)?o.args.filter(a=>typeof a=="string"):[];return{ts_utc:typeof o.ts_utc=="string"?o.ts_utc:"",epoch_ms:typeof o.epoch_ms=="number"&&Number.isFinite(o.epoch_ms)?o.epoch_ms:0,trace_id:typeof o.trace_id=="string"?o.trace_id:"",pid:typeof o.pid=="number"&&Number.isFinite(o.pid)?o.pid:-1,task_id:s,args:r,caller_mode:typeof o.caller_mode=="string"?o.caller_mode.toLowerCase():"unknown",executed_hot:o.executed_hot===!0,exit_code:typeof o.exit_code=="number"&&Number.isFinite(o.exit_code)?o.exit_code:0,ok:o.ok!==!1,error_code:typeof o.error_code=="string"?o.error_code:"",duration_ms:typeof o.duration_ms=="number"&&Number.isFinite(o.duration_ms)?o.duration_ms:0}}catch{return null}}function Po(t){return t===""?'""':/[\s"']/.test(t)?`"${t.replace(/\\/g,"\\\\").replace(/"/g,'\\"')}"`:t}function To(t){let e=/T(\d{2}:\d{2}:\d{2})/.exec(t);return e?e[1]:new Date().toISOString().slice(11,19)}function $t(t){let e=To(t.ts_utc),o=t.caller_mode.toUpperCase(),r=`[${o==="SDK"?" SDK ":o.padEnd(5)}]`,a;t.caller_mode==="agent"?a=`\x1B[36m${r}\x1B[0m`:t.caller_mode==="human"?a=`\x1B[32m${r}\x1B[0m`:t.caller_mode==="event"?a=`\x1B[35m${r}\x1B[0m`:a=`\x1B[33m${r}\x1B[0m`;let l=t.executed_hot?"\x1B[90m[HOT]\x1B[0m ":"\x1B[90m[COLD]\x1B[0m",c=t.ok?"\x1B[32m✓\x1B[0m":"\x1B[31m✗\x1B[0m",p=t.args.length>0?t.args.map(Po).join(" "):t.task_id,b=`\x1B[90m(${Math.round(t.duration_ms)}ms)\x1B[0m`,g=t.ok?"":` \x1B[31m[${t.error_code||`exit=${t.exit_code}`}]\x1B[0m`;return`\x1B[90m${e}\x1B[0m ${a} ${l} ${c} ${p} ${b}${g}\r
`}var lt=class{active=new Set;recent=new Map;trackStart(e){typeof e=="number"&&e>0&&this.active.add(e)}trackExit(e,o=Date.now()){typeof e=="number"&&e>0&&(this.active.delete(e),this.recent.set(e,o+Eo))}isSelfPid(e,o=Date.now()){if(e<=0)return!1;if(this.active.has(e))return!0;let s=this.recent.get(e);return s===void 0?!1:s>=o?!0:(this.recent.delete(e),!1)}prune(e=Date.now()){for(let[o,s]of this.recent.entries())s<e&&this.recent.delete(o)}},ct=class{perfDir;offsets=new Map;remainders=new Map;constructor(e){this.perfDir=Ot.join(e,".cache","logs","perf")}listRegularJsonlFiles(){let e;try{e=ue.readdirSync(this.perfDir).filter(s=>s.endsWith(".jsonl")).sort()}catch{return[]}let o=[];for(let s of e){let r=Ot.join(this.perfDir,s);try{let a=ue.lstatSync(r);if(a.isSymbolicLink()||!a.isFile())continue;o.push({name:s,fullPath:r,size:a.size})}catch{continue}}return o}seedToCurrentEof(){this.offsets.clear(),this.remainders.clear();for(let e of this.listRegularJsonlFiles())this.offsets.set(e.name,e.size)}pollNewRecords(){let e=this.listRegularJsonlFiles(),o=new Set,s=[];for(let r of e){o.add(r.name);let a=this.offsets.get(r.name);if((a===void 0||r.size<a)&&(a=0,this.remainders.delete(r.name)),r.size<=a){this.offsets.set(r.name,r.size);continue}let l=a,c=r.size-l;c>Mt&&(l=r.size-Mt,c=Mt,this.remainders.delete(r.name));let p,b=null;try{b=ue.openSync(r.fullPath,"r"),p=Buffer.allocUnsafe(c);let O=ue.readSync(b,p,0,c,l);p=p.subarray(0,O),this.offsets.set(r.name,l+O)}catch{continue}finally{if(b!==null)try{ue.closeSync(b)}catch{}}let g=this.remainders.get(r.name),k=g&&g.length>0?Buffer.concat([g,p]):p,v=0,E=k.indexOf(10,v);for(;E!==-1;){let O=k.subarray(v,E).toString("utf8"),S=No(O);S&&s.push(S),v=E+1,E=k.indexOf(10,v)}v<k.length?this.remainders.set(r.name,Buffer.from(k.subarray(v))):this.remainders.delete(r.name)}for(let r of Array.from(this.offsets.keys()))o.has(r)||(this.offsets.delete(r),this.remainders.delete(r));return s}};var G=q(require("node:fs")),Ae=q(require("node:path"));function Do(t,e=0,o=65536){let s=null;try{s=G.openSync(t,"r");let r=G.fstatSync(s),a=e;r.size<a&&(a=0);let l=r.size-a;if(l<=0)return{entries:[],nextOffset:a};let c=a,p=l;l>o&&(c=r.size-o,p=o);let b=Buffer.allocUnsafe(p),g=G.readSync(s,b,0,p,c),k=b.subarray(0,g),v=c+g,E=k;if(c>0){let W=k.indexOf(10);if(W===-1)return{entries:[],nextOffset:v};E=k.subarray(W+1)}let O=E.toString("utf8"),S=[];for(let W of O.split(/\r?\n/)){let R=W.trim();if(R)try{let F=JSON.parse(R);F&&typeof F=="object"&&!Array.isArray(F)&&S.push(F)}catch{}}return{entries:S,nextOffset:v}}catch{return{entries:[],nextOffset:e}}finally{if(s!==null)try{G.closeSync(s)}catch{}}}function Re(t){let e=null;try{e=G.openSync(t,"r");let o=G.readFileSync(e,"utf8");return JSON.parse(o)}catch{return null}finally{if(e!==null)try{G.closeSync(e)}catch{}}}function It(t,e,o){try{let s=se(t,e,!1);return s.exists?Re(s.realPath):null}catch(s){return o?.(s),null}}function ut(t,e){try{let o=se(t,e,!1);if(!o.exists)return null;let s=G.lstatSync(o.realPath);return!s.isFile()||s.isSymbolicLink()?null:`${s.mtimeMs}:${s.size}`}catch{return null}}function Tn(t,e,o){if(!/^[a-z][a-z0-9_-]{0,63}$/.test(o))throw new Error(`Invalid module ID: '${o}'`);let s=Ae.join(t,".vscode","schemas","config",`${o}.schema.json`),r=Ae.join(e,"config",o,"config.project.json"),a=Re(s),l=Re(r)??{};return{schema:a,projectLayer:l}}function Dn(t,e){let o=new Map,s=t?.by_task;if(s&&typeof s=="object"&&!Array.isArray(s))for(let[a,l]of Object.entries(s)){if(!l||typeof l!="object"||Array.isArray(l))continue;let c=l,p=typeof c.avg_ms=="number"?c.avg_ms:typeof c.max_ms=="number"?c.max_ms:0,b=typeof c.count=="number"?c.count:void 0,g=`online:${a}`;o.set(g,{turn_id:g,task_id:a,duration_ms:p,source:"online",count:b})}let r=t?.recent_turns??t?.turns;if(Array.isArray(r))for(let a of r){if(!a||typeof a!="object"||Array.isArray(a))continue;let l=a,c=typeof l.trace_id=="string"?l.trace_id:typeof l.turn_id=="string"?l.turn_id:"",p=typeof l.task_id=="string"?l.task_id:"unknown",b=typeof l.duration_ms=="number"?l.duration_ms:0;c&&o.set(c,{turn_id:c,task_id:p,duration_ms:b,source:"online"})}for(let a=e.length-1;a>=0;a-=1){let l=e[a],c=typeof l.trace_id=="string"?l.trace_id:typeof l.turn_id=="string"?l.turn_id:"";if(!c||o.has(c))continue;let p=typeof l.task_id=="string"?l.task_id:"unknown",b=typeof l.duration_ms=="number"?l.duration_ms:0,g=typeof l._source_uri=="string"?l._source_uri:void 0;o.set(c,{turn_id:c,task_id:p,duration_ms:b,source:"disk",source_uri:g})}return Array.from(o.values())}function Lt(t,e){let o=Ae.join(t,".cache","logs",e);try{let s=G.readdirSync(o).filter(l=>l.endsWith(".jsonl")),r=null,a=-1;for(let l of s)try{let c=G.lstatSync(Ae.join(o,l));if(!c.isFile()||c.isSymbolicLink())continue;(c.mtimeMs>a||c.mtimeMs===a&&(r===null||l>r))&&(a=c.mtimeMs,r=l)}catch{}return r?`cache://logs/${e}/${r}`:null}catch{return null}}var dt=class{perfDir;fileCache=new Map;constructor(e){this.perfDir=Ae.join(e,".cache","logs","perf")}scan(){let e;try{e=G.readdirSync(this.perfDir).filter(p=>p.endsWith(".jsonl")).sort()}catch{return this.fileCache.clear(),{latestPerfLogUri:null,entries:[]}}let o=null,s=-1,r=[];for(let p of e){let b=Ae.join(this.perfDir,p);try{let g=G.lstatSync(b);if(!g.isFile()||g.isSymbolicLink())continue;r.push({name:p,fullPath:b,mtimeMs:g.mtimeMs,size:g.size}),(g.mtimeMs>s||g.mtimeMs===s&&(o===null||p>o))&&(s=g.mtimeMs,o=p)}catch{continue}}let a=r.slice(-3),l=new Set(a.map(p=>p.name));for(let p of Array.from(this.fileCache.keys()))l.has(p)||this.fileCache.delete(p);let c=[];for(let p of a){let b=this.fileCache.get(p.name);if(b&&b.mtimeMs===p.mtimeMs&&b.size===p.size){for(let E of b.entries)c.push(E);continue}let g=Do(p.fullPath,0,65536),k=`cache://logs/perf/${p.name}`,v=g.entries.map(E=>({...E,_source_uri:k}));this.fileCache.set(p.name,{mtimeMs:p.mtimeMs,size:p.size,entries:v});for(let E of v)c.push(E)}return{latestPerfLogUri:o?`cache://logs/perf/${o}`:null,entries:c}}};function Je(t,e){if(!t||typeof t!="object"||Array.isArray(t))return null;let o=t[e];return o&&typeof o=="object"&&!Array.isArray(o)?o:null}var Ao=4,Ro=350,Mo=12,An=1e3,Rn=/^[a-z][a-z0-9_-]{0,63}$/,Oo=new Set(["core","vscode-support"]),$o=new Set([".git","node_modules",".venv","__pycache__"]);function On(t,e,o=!1){let s=t.replace(/\\/g,"/").replace(/^\/+/,""),r=s.split("/");for(let a of r)if($o.has(a))return!0;if(!o){let a=e.replace(/\\/g,"/").replace(/^\.\//,"").replace(/\/+$/,""),l=a&&a!=="."?`${a}/.cache/`:".cache/";if(s.startsWith(l)||s.includes("/.cache/"))return!0}return!1}var pt=class{constructor(e=Ro,o=Ao){this.debounceMs=e;this.maxConcurrent=o}timers=new Map;inFlight=new Set;dirty=new Set;visible=new Map;stale=new Set;suspended=new Set;runners=new Map;waitQueue=[];activeCount=0;disposed=!1;register(e,o,s=!0){this.runners.set(e,o),this.visible.set(e,s)}setVisible(e,o){return this.visible.set(e,o),o&&this.stale.has(e)&&!this.suspended.has(e)?(this.stale.delete(e),this.triggerNow(e),!0):!1}setSuspended(e,o){if(o){this.suspended.add(e);let r=this.timers.get(e);r&&(clearTimeout(r),this.timers.delete(e)),this.dirty.delete(e),this.stale.delete(e);return}this.suspended.delete(e)&&(this.visible.get(e)===!1?this.stale.add(e):this.triggerNow(e))}scheduleDebounced(e){if(this.disposed||this.suspended.has(e))return;if(this.visible.get(e)===!1){this.stale.add(e);return}let o=this.timers.get(e);o&&clearTimeout(o);let s=setTimeout(()=>{this.timers.delete(e),this.triggerNow(e)},this.debounceMs);this.timers.set(e,s)}triggerNow(e){if(!(this.disposed||this.suspended.has(e))){if(this.visible.get(e)===!1){this.stale.add(e);return}if(this.inFlight.has(e)){this.dirty.add(e);return}this.executeSingleFlight(e)}}acquireSlot(){return this.activeCount<this.maxConcurrent?(this.activeCount+=1,Promise.resolve()):new Promise(e=>{this.waitQueue.push(()=>{this.activeCount+=1,e()})})}releaseSlot(){this.activeCount=Math.max(0,this.activeCount-1);let e=this.waitQueue.shift();e&&e()}async executeSingleFlight(e){let o=this.runners.get(e);if(o){this.inFlight.add(e);try{await this.acquireSlot();try{this.disposed||await o()}catch{}finally{this.releaseSlot()}}finally{this.inFlight.delete(e),!this.disposed&&!this.suspended.has(e)&&this.dirty.has(e)&&(this.dirty.delete(e),this.visible.get(e)!==!1?this.executeSingleFlight(e):this.stale.add(e))}}}dispose(){this.disposed=!0;for(let e of this.timers.values())clearTimeout(e);this.timers.clear(),this.dirty.clear(),this.stale.clear()}};function $n(t){let e=0;function o(s,r){if(r>Mo||e>=An)return[];let a=[];for(let l of s){if(e>=An)break;e+=1;let c=Array.isArray(l.children)?o(l.children,r+1):[];a.push({...l,children:c})}return a}return o(Array.isArray(t.nodes)?t.nodes:[],1)}function pe(t){if(!t||typeof t!="object")return null;let e=typeof t.resource_uri=="string"&&t.resource_uri.trim()?t.resource_uri.trim():null,o=t.command?.kind==="open_file"&&typeof t.command.target_uri=="string"&&t.command.target_uri.trim()?t.command.target_uri.trim():null,s=e??o;if(!s)return null;let r=t.resource_kind==="dir"?"dir":"file",a=r==="file"&&s.toLowerCase().endsWith(".md");return{uri:s,kind:r,isMarkdown:a}}function In(t,e){let o=[],s=pe(t);if(s&&(o.push("res:any",s.kind==="dir"?"res:dir":"res:file"),s.isMarkdown&&o.push("res:md")),Array.isArray(t.action_ids)&&t.action_ids.length>0)for(let r of t.action_ids)e.has(r)&&o.push(`act:${r}`);return o.length>0?`yscbNode ${o.join(" ")}`:void 0}function Ln(t,e,o,s){let r=pe(o),a=Array.isArray(o.action_ids)?o.action_ids.filter(c=>s.has(c)):[];if(!r&&a.length===0)return null;let l={webviewSection:"yscbNode",preventDefaultContextMenuItems:!0,yscbViewId:t,yscbNodeId:e};r&&(l.yscbResAny=!0,r.kind==="dir"?l.yscbResDir=!0:(l.yscbResFile=!0,r.isMarkdown&&(l.yscbResMd=!0)));for(let c of a)l[`yscbAct_${c}`]=!0;return l}var ft=class{lastBootId=null;lastTasksHandled=null;selfBudget=0;inFlightSelf=0;preAbsorbedInFlight=0;recordSelfDispatch(){this.selfBudget+=1}cancelSelfDispatch(){this.selfBudget>0&&(this.selfBudget-=1)}beginSelfCall(){this.inFlightSelf+=1}finishSelfCall(e){if(this.inFlightSelf>0&&(this.inFlightSelf-=1),this.preAbsorbedInFlight>0){this.preAbsorbedInFlight-=1;return}e&&this.lastBootId!==null&&(this.selfBudget+=1)}reset(){this.lastBootId=null,this.lastTasksHandled=null,this.selfBudget=0,this.inFlightSelf=0,this.preAbsorbedInFlight=0}observeSnapshot(e,o){if(this.lastBootId===null||this.lastTasksHandled===null)return this.lastBootId=e,this.lastTasksHandled=o,this.selfBudget=0,this.preAbsorbedInFlight=0,!1;if(e!==this.lastBootId)return this.lastBootId=e,this.lastTasksHandled=o,this.selfBudget=0,this.preAbsorbedInFlight=0,!0;let s=Math.max(0,o-this.lastTasksHandled);if(this.lastTasksHandled=o,s===0)return!1;let r=Math.min(s,this.selfBudget);this.selfBudget-=r;let a=s-r;if(a>0){let l=Math.max(0,this.inFlightSelf-this.preAbsorbedInFlight),c=Math.min(a,l);this.preAbsorbedInFlight+=c,a-=c}return a>0}};function Io(t,e){let o=t.replace(/\\/g,"/").replace(/^\/+/,"");for(let s of e){let r=s.replace(/\\/g,"/").replace(/^\/+/,"").replace(/\/+$/,"");if(!(!r||r===".")&&(o===r||o.startsWith(`${r}/`)))return!0}return!1}function jn(t,e){let o=t.filter(r=>r.relPosixPath&&!Io(r.relPosixPath,e)).sort((r,a)=>r.relPosixPath.localeCompare(a.relPosixPath));if(o.length===0)return null;let s=o.slice(0,100).map(r=>{let a=r.relPosixPath.lastIndexOf("/"),l=a>=0?r.relPosixPath.slice(a+1):r.relPosixPath,c=a>=0?r.relPosixPath.slice(0,a):"",p=`project://${r.relPosixPath}`;return{id:`yscb:git:file:${r.relPosixPath}`,label:`${r.badge}  ${l}`,description:c,tooltip:`[${r.badge}] ${r.relPosixPath} (Click for Git Diff)`,icon:"diff",icon_color:r.badgeColor,command:{kind:"open_git_diff",target_uri:p},resource_uri:p,resource_kind:"file"}});return o.length>100&&s.push({id:"yscb:git:overflow",label:`… and ${o.length-100} more changed file(s)`,icon:"ellipsis",icon_color:"muted"}),{id:"yscb:git:changed",label:`Changed Files (${o.length})`,icon:"git-branch",icon_color:"blue",expanded:!1,children:s}}function Bn(t,e){if(!e)return[...t];let o=[...t],s=o.findIndex(r=>Array.isArray(r.children)&&r.children.length>0);return s>=0?o.splice(s,0,e):o.push(e),o}function fe(t){return Oo.has(t)}function Fn(t,e,o){if(!Rn.test(e))throw new Error(`Invalid module ID: '${e}'`);let s=new Set;for(let r of t)typeof r=="string"&&Rn.test(r)&&s.add(r);return o?s.add(e):s.delete(e),Array.from(s).sort()}function mt(t){let e=Number.isFinite(t)&&t>=0?Math.floor(t):0;if(e<60)return`${e}s`;let o=Math.floor(e/60),s=e%60;if(o<60)return s>0?`${o}m ${s}s`:`${o}m`;let r=Math.floor(o/60),a=o%60;return a>0?`${r}h ${a}m`:`${r}h`}function jt(t){if(!t||typeof t!="object"||Array.isArray(t))return null;let e=t.draining===!0,o=t.quiesced===!0,s=t.resuming===!0,r=t.reloading_all===!0,a=Array.isArray(t.reloading_modules)?t.reloading_modules.map(p=>String(p)).filter(p=>p.length>0):[],l=typeof t.quiesce_waiters=="number"&&t.quiesce_waiters>0?t.quiesce_waiters:0;if(!e&&!o&&!s&&!r&&a.length===0&&l===0)return null;let c=[];return o&&c.push("quiesced"),e&&c.push("draining"),s&&c.push("resuming"),r&&c.push("reloading_all"),a.length>0&&c.push(`reloading=[${a.join(", ")}]`),typeof t.epoch=="number"&&c.push(`epoch=${t.epoch}`),t.leased===!0&&c.push("leased"),l>0&&c.push(`waiters=${l}`),c.join(", ")}function Ne(t,e=0){return typeof t=="number"&&Number.isFinite(t)?t:e}function Mn(t){let e=Number.isFinite(t)&&t>=0?Math.floor(t):0;if(e<60)return"<1m";let o=Math.floor(e/60);if(o<60)return`${o}m`;let s=Math.floor(o/60),r=o%60;return r>0?`${s}h ${r}m`:`${s}h`}function Bt(t,e,o=null){if(o==="reloading")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · RELOADING",tooltip:`**YS-Codebase Daemon** — Reloading workspace modules...

Click to open the YS-Codebase panel.`,severity:"normal"};if(o==="starting"||t==="CONNECTING")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · STARTING",tooltip:`**YS-Codebase Daemon** — Connecting...

Click to open the YS-Codebase panel.`,severity:"normal"};if(o==="stopping"||t==="STOPPING")return{text:"$(sync~spin) YSCB",collapsedTitle:"Daemon · STOPPING",tooltip:`**YS-Codebase Daemon** — Stopping...

Click to open the YS-Codebase panel.`,severity:"warning"};if(!e||t!=="ONLINE")return{text:"$(circle-slash) YSCB",collapsedTitle:"Daemon · OFFLINE",tooltip:["**YS-Codebase Daemon** — `OFFLINE`","","Daemon is sleeping (will not auto-wake).","","[$(play) Start Daemon](command:yscb.startDaemon) · [$(output) Latest Log](command:yscb.openLatestDaemonLog)"].join(`
`),severity:"normal"};let s=Math.round(Ne(e.daemon_rss_mb)),r=e.idle_ttl_remaining_sec===null?"exempt":`~${Mn(Ne(e.idle_ttl_remaining_sec))}`,a=Mn(Ne(e.uptime_sec)),l=Array.isArray(e.degraded_modules)?e.degraded_modules:[],c=Ne(e.background_error_count),p=Array.isArray(e.active_locks)?e.active_locks:[],b=Array.isArray(e.active_tier1_workers)?e.active_tier1_workers:[],g=Math.max(Ne(e.total_in_flight_tasks),Array.isArray(e.in_flight_tasks)?e.in_flight_tasks.length:0),k=Ne(e.active_foreground_calls)+Ne(e.active_background_turns),v=jt(e.quiesce_state),E=e.quiesce_state,O=String(e.state||"UNKNOWN").toUpperCase(),S=O==="RELOADING"||!!(E&&typeof E=="object"&&!Array.isArray(E)&&(E.reloading_all===!0||Array.isArray(E.reloading_modules)&&E.reloading_modules.length>0)),W=!S&&(g>0||k>0||O!=="READY"),R=[];l.length>0&&R.push(`degraded:${l.length}`),c>0&&R.push(`bgErr:${c}`);let F="normal",y=S||W?"$(sync~spin)":"$(pulse)";R.length>0?(F=l.length>0?"error":"warning",y="$(warning)"):v&&!S&&(F="warning",y="$(debug-pause)");let _=`${y} YSCB`,H=S?`Daemon · RELOADING (${s}M)`:W?`Daemon · RUNNING (${s}M)`:R.length>0?`Daemon · ${O} (${R.join(", ")})`:`Daemon · READY (${s}M)`,Z=[`**YS-Codebase Daemon** — \`${S?"RELOAD":W?"RUNNING":O}\``,"",`- **PID / Port**: \`${e.pid}\` / \`${e.port}\``,`- **Memory / Uptime**: \`~${s} MiB\` · \`${a}\``,`- **Idle TTL**: \`${r}\``,`- **Tasks**: handled \`${Ne(e.tasks_handled)}\` · in-flight \`${g}\` · workers \`${b.length}\``,`- **Health**: locks \`${p.length}\` · degraded \`${l.length}\` · bg errors \`${c}\``];return v&&Z.push(`- **Quiesce**: \`${v}\``),Z.push("","[$(refresh) Reload](command:yscb.reloadDaemon) · [$(debug-stop) Stop](command:yscb.stopDaemon) · [$(output) Daemon Log](command:yscb.openLatestDaemonLog)"),{text:_,collapsedTitle:H,tooltip:Z.join(`
`),severity:F}}function K(t,e=0){return typeof t=="number"&&Number.isFinite(t)?t:e}function Vn(t,e,o,s,r,a){let l=Object.entries(a).map(([T,$])=>({scheme:T,rel:$})),c=[...s].sort((T,$)=>$.duration_ms-T.duration_ms).slice(0,8).map(T=>({taskId:T.task_id,avgMs:T.duration_ms,count:T.count,sourceUri:T.source_uri}));if(!e||t!=="ONLINE"){let T=o==="starting"||t==="CONNECTING"?"STARTING":o==="stopping"||t==="STOPPING"?"STOPPING":"OFFLINE";return{connectionState:t,busyAction:o,online:!1,badgeText:T,badgeTone:T==="OFFLINE"?"muted":"yellow",pidPort:"-",ttlText:"-",ttlPercent:0,memoryValue:"-",memorySub:"-",uptimeValue:"-",uptimeSub:"-",tasksValue:"0",healthValue:"-",healthSub:"0L · 0E",healthTone:"muted",inFlightCount:0,inFlightTask:"",inFlightTooltip:"Daemon is sleeping (zero auto-wake).",alerts:[],workers:[],schedules:[],perfRows:c,logs:r,uriSpaces:l}}let p=e.quiesce_state,b=jt(p),g=String(e.state||"UNKNOWN").toUpperCase(),k=o==="reloading"||g==="RELOADING"||!!(p&&typeof p=="object"&&!Array.isArray(p)&&(p.reloading_all===!0||Array.isArray(p.reloading_modules)&&p.reloading_modules.length>0)),v=Array.isArray(e.in_flight_tasks)?e.in_flight_tasks:[],E=Math.max(K(e.total_in_flight_tasks),v.length),O=K(e.queued_background_events),S=K(e.active_foreground_calls)+K(e.active_background_turns),W=!k&&(E>0||S>0||g!=="READY"),R=Array.isArray(e.degraded_modules)?e.degraded_modules:[],F=Array.isArray(e.recent_background_errors)?e.recent_background_errors:[],y=Math.max(K(e.background_error_count),F.length),_=Array.isArray(e.active_locks)?e.active_locks:[],H=Array.isArray(e.active_tier1_workers)?e.active_tier1_workers:[],ee=Array.isArray(e.periodic_schedules)?e.periodic_schedules:[],Z=k?"RELOAD":W?"RUNNING":g,Y="green";R.length>0||y>0?(R.length>0&&(Z="DEGRADED"),Y="red"):(k||b)&&(Y="yellow");let he=e.idle_ttl_remaining_sec,Ge=he===null?"exempt":mt(K(he)),ge=he===null?100:Math.max(0,Math.min(100,Math.round(K(he)/600*100))),Pe=H.reduce((T,$)=>T+K($.rss_mb),0),be=H.length>0?`+${Pe.toFixed(0)}M · ${H.length}w`:"daemon",ie=[];for(let T of R)ie.push({tone:"red",text:`Degraded: ${T}`});b&&ie.push({tone:"yellow",text:`Quiesce: ${b}`});for(let T of F.slice(0,5)){let $=T;ie.push({tone:"red",text:`${String($.code??"BG_ERROR")}: ${String($.source_task??$.task_id??"unknown")} — ${String($.message??"")}`})}for(let T of _.slice(0,6)){let $=T,ve=`Lock ${String($.resource_key??$.name??"?")} [${String($.mode??"locked")}]`;ie.push({tone:"muted",text:ve})}let te=v.map(T=>{let $=T,ve=String($.task_id??"unknown"),ae=String($.priority??"fg"),J=Math.round(K($.elapsed_ms));return{taskId:ve,prio:ae,elapsed:J}}),He=E+O,ye="";te.length>0?ye=te[0].taskId:O>0?ye="queued":k?ye="reloading":g!=="READY"?ye=g.toLowerCase():S>0&&(ye="background");let ke=te.map((T,$)=>`${$+1}. ${T.taskId} [${T.prio}] ${T.elapsed}ms`);E>te.length&&ke.push(`… +${E-te.length} more active`),O>0&&ke.push(`Queued background events: ${O}`);let ze=ke.length>0?ke.join(`
`):k?"Daemon is reloading modules.":g!=="READY"?`Daemon phase: ${g}`:S>0?`Active daemon turns: ${S}`:"No active or queued tasks.",je=H.map(T=>{let $=T,ve=String($.group??$.venv_group??"worker"),ae=K($.pid),J=K($.rss_mb).toFixed(1),V=K($.peak_rss_mb).toFixed(0),_e=K($.recycle_count);return{group:ve,meta:`${ae} · ${J}M/${V}M${_e>0?` r${_e}`:""}`}}),bt=ee.map(T=>{let $=T.next_due_in_sec===null?"":` · ${mt(T.next_due_in_sec)}`,ve=T.in_flight?"RUN":T.enabled?"ON":"OFF";return{taskId:T.task_id,enabled:T.enabled,meta:`${ve} ${Math.round(T.interval_sec)}s${$}`}});return{connectionState:t,busyAction:o,online:!0,badgeText:Z,badgeTone:Y,pidPort:`${e.pid}:${e.port}`,ttlText:Ge,ttlPercent:ge,memoryValue:`${K(e.daemon_rss_mb).toFixed(1)} MiB`,memorySub:be,uptimeValue:mt(K(e.uptime_sec)),uptimeSub:String(e.boot_id||"").slice(0,8),tasksValue:String(K(e.tasks_handled)),healthValue:R.length>0?"DEGRADED":y>0?"ERROR":b?"QUIESCED":"OK",healthSub:`${_.length}L · ${y}E`,healthTone:R.length>0||y>0?"red":b?"yellow":"",inFlightCount:He,inFlightTask:ye,inFlightTooltip:ze,alerts:ie,workers:je,schedules:bt,perfRows:c,logs:r,uriSpaces:l}}var Ft=`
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
.prog-row { display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 11px; margin-top: 3px; }
.prog-row.aligned { padding-left: 19px; }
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
`,Lo=`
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
${Lo}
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
</html>`}function Jn(t){return`<!DOCTYPE html>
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
</html>`}function Un(t,e){let o=new Map;t&&(o.set("__header__",{id:"__header__",label:t.title,command:t.command??null,resource_uri:t.resource_uri??null,resource_kind:t.resource_kind??"",action_ids:t.action_ids??[],action_args:t.action_args??{}}),t.breadcrumb_label&&o.set("__breadcrumb__",{id:"__breadcrumb__",label:t.breadcrumb_label,command:t.breadcrumb_command??null,resource_uri:t.breadcrumb_resource_uri??t.breadcrumb_command?.target_uri??null,resource_kind:"file"}));let s=r=>{for(let a of r)o.set(a.id,a),Array.isArray(a.children)&&a.children.length>0&&s(a.children)};return s(e),o}function Gn(t,e){return`<!DOCTYPE html>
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
</html>`}var Hn=q(require("node:crypto"));function jo(t){return["--cold","--json","config","inspect","--",t]}function Bo(t,e,o,s){return["--cold","--json","config","set",...s?["--local"]:[],"--",t,e,JSON.stringify(o)]}function Fo(t,e){return["--cold","--json","config","unset","--local","--",t,e]}function Le(t,e,o,s){if(!t||typeof t!="object"||Array.isArray(t)||o>16)return!1;let r=t;if(r.writeOnly===!0||r["x-yscb-secret"]===!0)return!0;if(typeof r.$ref=="string"){let a=r.$ref;if(!s.has(a)){let l=/^#\/(?:\$defs|definitions)\/(.+)$/.exec(a),c=e.$defs??e.definitions;if(l&&c&&typeof c=="object"&&Object.prototype.hasOwnProperty.call(c,l[1])){let p=new Set(s);if(p.add(a),Le(c[l[1]],e,o+1,p))return!0}}}for(let a of["properties","patternProperties"]){let l=r[a];if(l&&typeof l=="object"&&!Array.isArray(l)){for(let c of Object.values(l))if(Le(c,e,o+1,s))return!0}}for(let a of["additionalProperties","items"]){let l=r[a];if(l&&typeof l=="object"){if(Array.isArray(l)){for(let c of l)if(Le(c,e,o+1,s))return!0}else if(Le(l,e,o+1,s))return!0}}for(let a of["anyOf","oneOf","allOf"]){let l=r[a];if(Array.isArray(l)){for(let c of l)if(Le(c,e,o+1,s))return!0}}return!1}function zn(t,e){if(!t||typeof t!="object")return!1;let o=t.properties;return!o||typeof o!="object"||Array.isArray(o)||!Object.prototype.hasOwnProperty.call(o,e)?!1:Le(o[e],t,0,new Set)}async function Wt(t){if(t.rpc.getState()==="ONLINE"){let s=await t.rpc.callTask("core.config.inspect",{module:t.modId},{priority:"background",allowConditional:!1}),r=xe(s),a=Je(r,"data")??r;if(a)return{mode:"online",data:a}}if(t.loadLocalWhileSleeping){let s=await t.headless.run(jo(t.modId),!1),r=JSON.parse(s.stdout);if("ok"in r&&r.ok!==!0){let c=r.error,p=typeof c?.message=="string"?c.message:"Cold config inspect failed.";throw new Error(p)}let a=r.value&&typeof r.value=="object"&&!Array.isArray(r.value)?r.value:void 0;return{mode:"cold_local",data:a?.data??a??r.data??r}}let{schema:e,projectLayer:o}=Tn(t.realProjectRoot,t.realYscbRoot,t.modId);return{mode:"offline",data:{module:t.modId,effective:o,schema:e,project_layer:o,local_layer:void 0,configured_local_secrets:void 0}}}async function Jt(t){if(t.isSecret){if(t.typedValue===""||t.typedValue===null)return{skipped:!0,transport:"none"};t.rpc.getState()!=="ONLINE"&&(t.onStatus?.("Starting daemon to store secret securely..."),await t.headless.run(["--json","daemon","start"],!1),await t.rpc.waitForOnline(t.wakeTimeoutMs??1e4))}if(t.isSecret||t.rpc.getState()==="ONLINE"){let e=await t.rpc.callTask("core.config.set",{module:t.modId,key:t.key,value:JSON.stringify(t.typedValue),local:t.isSecret||t.local},{priority:"foreground",allowConditional:!0});return xe(e),{transport:"rpc"}}return await t.headless.run(Bo(t.modId,t.key,t.typedValue,t.local),!1),{transport:"cold_cli"}}async function Ut(t){if(t.rpc.getState()==="ONLINE"){let e=await t.rpc.callTask("core.config.unset",{module:t.modId,key:t.key,local:!0},{priority:"foreground",allowConditional:!0});return xe(e),{transport:"rpc"}}return await t.headless.run(Fo(t.modId,t.key),!1),{transport:"cold_cli"}}function Ue(){return Hn.randomBytes(16).toString("base64url")}function Yn(t,e,o){let s=JSON.stringify(o).replace(/</g,"\\u003c").replace(/>/g,"\\u003e"),r=e.replace(/[<>&"']/g,"");return`<!DOCTYPE html>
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
</html>`}function qn(t){return{run:(e,o=!1)=>{let s=t.resolvePy();return xn({pythonExe:s.executable,launcherFlags:s.launcherFlags,realYscbEntryPath:t.realYscbEntryPath,realHostDir:t.realHostDir,argv:e,agentEnvPrefixes:t.agentEnvPrefixes,isSecret:o})}}}var gt=class{constructor(e=new Set){this.allowedActionIds=e}emitter=new d.EventEmitter;onDidChangeTreeData=this.emitter.event;nodes=[];setNodes(e){this.nodes=e,this.emitter.fire()}getTreeItem(e){let s=Array.isArray(e.children)&&e.children.length>0?e.expanded?d.TreeItemCollapsibleState.Expanded:d.TreeItemCollapsibleState.Collapsed:d.TreeItemCollapsibleState.None,r=new d.TreeItem(e.label,s);if(r.id=e.id,r.description=e.description,r.tooltip=e.tooltip||e.description||e.label,e.icon){let l={green:"testing.iconPassed",yellow:"list.warningForeground",red:"testing.iconFailed",blue:"textLink.foreground",muted:"disabledForeground"},c=e.icon_color?l[e.icon_color]:void 0;r.iconPath=c?new d.ThemeIcon(e.icon,new d.ThemeColor(c)):new d.ThemeIcon(e.icon)}e.command&&(r.command={command:"yscb._dispatchNodeCommand",title:e.label,arguments:[e.command]});let a=In(e,this.allowedActionIds);return a&&(r.contextValue=a),r}getChildren(e){return e?e.children??[]:this.nodes}dispose(){this.emitter.dispose()}};function ht(t){try{return Xn.createHash("sha256").update(me.readFileSync(t)).digest("hex")}catch{return null}}function Vo(t){let e=d.window.createOutputChannel("YS-Codebase");t.subscriptions.push(e);let o=t.extensionPath,s=j.join(o,"yscb-workspace.json"),r=Re(s),a=d.workspace.workspaceFolders?.[0];if(!r||!a){e.appendLine("[yscb] Missing yscb-workspace.json or workspace folder; standing by.");return}let l=ht(j.join(o,"package.json")),c=ht(j.join(o,"dist","extension.js")),p="",b=n=>{let i=n!==void 0?n:Re(s);if(!i)return;let u=ht(j.join(o,"package.json")),f=ht(j.join(o,"dist","extension.js")),h=l!==null&&u!==null&&u!==l||c!==null&&f!==null&&f!==c,m=u!==null&&u!==i.package_json_sha256||f!==null&&f!==i.extension_bundle_sha256;if(h||m){let C=`${u??""}:${f??""}:${i.package_json_sha256}:${i.extension_bundle_sha256}`;if(C===p)return;p=C,e.appendLine("[yscb] Extension manifest or bundle updated on disk; reload window recommended."),d.window.showInformationMessage("YSCB workspace extension updated. Reload window to apply.","Reload Window").then(x=>{x==="Reload Window"&&d.commands.executeCommand("workbench.action.reloadWindow")})}};b();let g=me.realpathSync.native(a.uri.fsPath),k=me.realpathSync.native(j.resolve(g,r.host_dir_rel)),v=me.realpathSync.native(j.resolve(g,r.yscb_root_rel)),E=j.resolve(g,r.yscb_entry_rel),O=j.join(v,".cache","daemon","daemon.json"),S={realProjectRoot:g,realHostDir:k,realYscbRoot:v,uriMounts:r.uri_mounts??{project:"."}},W=new nt,R=()=>{let n=d.workspace.getConfiguration("python").get("defaultInterpreterPath")??"";return W.resolve(k,r.python_executable_hint,n)},F=qn({resolvePy:R,realYscbEntryPath:E,realHostDir:k,agentEnvPrefixes:r.agent_env_prefixes??[]}),y=new at(O,v,k,n=>e.appendLine(`[rpc] ${n}`));t.subscriptions.push({dispose:()=>y.dispose()});let _=new pt;t.subscriptions.push({dispose:()=>_.dispose()});let H=new ft,ee=new Map,Z=n=>{if(!n||typeof n!="object")return;let i=n;if(typeof i.yscbViewId=="string"&&typeof i.yscbNodeId=="string")return ee.get(i.yscbViewId)?.get(i.yscbNodeId);if(typeof i.id=="string"&&typeof i.label=="string")return n},Y=null,he=!1,Ge=!1,ge=null,Pe=n=>{ge&&(clearTimeout(ge),ge=null),Ge!==n&&(Ge=n,d.commands.executeCommand("setContext","yscb.daemonHover",n))};t.subscriptions.push({dispose:()=>Pe(!1)}),d.commands.executeCommand("setContext","yscb.daemonHover",!1);let be=null,ie=!1,te=null,He="",ye="",ke=(n=!1)=>{if(te){if(Y&&he){let i=te,u=JSON.stringify([i.online,i.pidPort,i.uptimeValue,i.badgeText,i.badgeTone,i.memorySub,i.memoryValue,i.healthSub,i.healthTone,i.healthValue,i.tasksValue,i.inFlightTask,i.inFlightCount,i.inFlightTooltip]);(n||u!==He)&&(He=u,Y.webview.postMessage({type:"daemonState",payload:te}))}if(be&&ie){let i=te,u=JSON.stringify([i.online,i.alerts,i.workers,i.schedules,i.perfRows,i.logs,i.uriSpaces]);(n||u!==ye)&&(ye=u,be.webview.postMessage({type:"daemonState",payload:te}))}}},ze=async()=>{},je=()=>{},bt={resolveWebviewView(n){Y=n,he=!1,n.webview.options={enableScripts:!0},n.webview.html=Wn(Ue()),n.webview.onDidReceiveMessage(i=>{if(i?.type==="ready")he=!0,ke(!0);else if(i?.type==="hover")if(i.active===!0)Pe(!0);else{ge&&clearTimeout(ge);let u=i.towardHeader===!0?2500:150;ge=setTimeout(()=>{ge=null,Pe(!1)},u)}}),n.onDidChangeVisibility(()=>{je(),n.visible?_.triggerNow("builtin:daemon"):Pe(!1)}),n.onDidDispose(()=>{Pe(!1),Y===n&&(Y=null,he=!1)}),je()}},T={resolveWebviewView(n){be=n,ie=!1,n.webview.options={enableScripts:!0},n.webview.html=Jn(Ue()),n.webview.onDidReceiveMessage(async i=>{i?.type==="ready"?(ie=!0,ke(!0),_.triggerNow("builtin:daemon")):i?.type==="openUri"&&typeof i.uri=="string"&&await ze({kind:"open_file",target_uri:i.uri})}),n.onDidChangeVisibility(()=>{n.visible&&_.triggerNow("builtin:daemon")}),n.onDidDispose(()=>{be===n&&(be=null,ie=!1)})}},$=new gt(new Set(["hide_module","unhide_module"]));t.subscriptions.push(d.window.registerWebviewViewProvider("yscb.daemonRuntime",bt,{webviewOptions:{retainContextWhenHidden:!1}}),d.window.registerWebviewViewProvider("yscb.daemonProfiling",T,{webviewOptions:{retainContextWhenHidden:!1}}),$);let ve=d.window.createTreeView("yscb.modulesConfig",{treeDataProvider:$}),ae=d.window.createStatusBarItem(d.StatusBarAlignment.Left,100);ae.command="workbench.view.extension.yscb-explorer",ae.show(),t.subscriptions.push(ve,ae);let J=null,V=new Set(Array.isArray(r.hidden_modules)?r.hidden_modules:[]),_e=new Set(V),Me=0,Be=0,Ht=Promise.resolve(),Qn=new dt(v),yt=new ot(v),Ye=[],vt=[],wt=[],Te=()=>{},le=null,xt=new Map;t.subscriptions.push(d.window.onDidCloseTerminal(n=>{let i=xt.get(n);i!==void 0&&(xt.delete(n),n.exitStatus&&n.exitStatus.code&&n.exitStatus.code!==0&&d.window.showWarningMessage(`YSCB task '${i}' exited with code ${n.exitStatus.code}.`),_.triggerNow("builtin:daemon"))}));let qe=(n,i)=>{let u=R(),f=process.platform==="win32"?"windows":process.platform==="darwin"?"osx":"linux",h=d.workspace.getConfiguration("terminal.integrated").get(`env.${f}`)??{},m=d.window.createTerminal({name:`YSCB: ${n}`,shellPath:u.executable,shellArgs:[...u.launcherFlags,E,...i],cwd:k,env:wn(process.env,h,r.agent_env_prefixes??[])});xt.set(m,n),m.show(!1)},zt=async n=>{let i=d.window.createWebviewPanel(`yscbConfig.${n}`,`YSCB Config: ${n}`,d.ViewColumn.Active,{enableScripts:!0,retainContextWhenHidden:!1}),u=!1;i.onDidDispose(()=>{u=!0});let f=w=>{u||i.webview.postMessage(w)},h=Ue(),m;try{m=await Wt({modId:n,rpc:y,realProjectRoot:g,realYscbRoot:v,headless:F})}catch(w){u||i.dispose(),d.window.showErrorMessage(w instanceof Error?w.message:String(w));return}if(u)return;let C=m.mode==="cold_local",x=m.data.schema,A=(w,M)=>{n==="vscode-support"&&w==="hidden_modules"&&Array.isArray(M.data.effective?.hidden_modules)&&(V=new Set(M.data.effective.hidden_modules.filter(U=>typeof U=="string")),_e=new Set(V),Te())},B=async w=>{let M=await Wt({modId:n,rpc:y,realProjectRoot:g,realYscbRoot:v,loadLocalWhileSleeping:(C||w)&&y.getState()!=="ONLINE",headless:F});return M.mode==="cold_local"&&(C=!0),M.data.schema&&(x=M.data.schema),M};i.webview.html=Yn(h,n,m),i.webview.onDidReceiveMessage(async w=>{if(!u)try{if(w.type==="loadLocal"){C=!0;let M=await B(!0);f({type:"state",payload:M})}else if(w.type==="save"&&typeof w.key=="string"){let M=zn(x,w.key)||!!w.isSecret,U=M||!!w.local;await Jt({modId:n,key:w.key,typedValue:w.value,local:U,isSecret:M,rpc:y,headless:F,onStatus:ce=>f({type:"status",text:ce})});let ne=await B(U);A(w.key,ne),f({type:"state",payload:ne})}else if(w.type==="clearSecret"&&typeof w.key=="string"){if(await d.window.showWarningMessage(`Clear local secret '${n}.${w.key}'?`,{modal:!0},"Clear")!=="Clear"||u)return;await Ut({modId:n,key:w.key,rpc:y,headless:F});let U=await B(!0);f({type:"state",payload:U})}else if(w.type==="unsetLocal"&&typeof w.key=="string"){await Ut({modId:n,key:w.key,rpc:y,headless:F});let M=await B(!0);A(w.key,M),f({type:"state",payload:M}),f({type:"status",text:`Reset '${w.key}' local override.`})}}catch(M){let U=M instanceof Error?M.message:String(M);f({type:"status",text:`Error: ${U}`})}})},Se=async(n,i,u)=>{if(i)try{let f=se(i,S,!1);if(!f.exists){d.window.showInformationMessage(`File does not exist yet: ${f.relPath}`);return}let h=d.Uri.file(f.realPath);if(n==="open_file"){let m=await d.workspace.openTextDocument(h),C=await d.window.showTextDocument(m);if(typeof u=="number"&&u>=1){let x=new d.Position(u-1,0);C.selection=new d.Selection(x,x),C.revealRange(new d.Range(x,x))}}else if(n==="open_preview")if(f.realPath.toLowerCase().endsWith(".md"))await d.commands.executeCommand("markdown.showPreview",h);else{let m=await d.workspace.openTextDocument(h);await d.window.showTextDocument(m)}else if(n==="open_preview_side")if(f.realPath.toLowerCase().endsWith(".md"))await d.commands.executeCommand("markdown.showPreviewToSide",h);else{let m=await d.workspace.openTextDocument(h);await d.window.showTextDocument(m,d.ViewColumn.Beside)}else if(n==="reveal_in_explorer")await d.commands.executeCommand("revealInExplorer",h);else if(n==="copy_relative_path"){let m=j.relative(g,f.realPath).replace(/\\/g,"/");await d.env.clipboard.writeText(m||".")}else n==="copy_path"&&await d.env.clipboard.writeText(f.realPath)}catch(f){d.window.showErrorMessage(f instanceof Error?f.message:String(f))}},Ke=async n=>{try{if(n.kind==="open_file"&&n.target_uri)await Se(n.preview===!0?"open_preview":"open_file",n.target_uri,n.line);else if(n.kind==="open_git_diff"&&n.target_uri){let i=se(n.target_uri,S,!0),u=d.Uri.file(i.realPath);try{await d.commands.executeCommand("git.openChange",u)}catch{if(!i.exists){d.window.showInformationMessage(`File does not exist yet: ${i.relPath}`);return}let f=await d.workspace.openTextDocument(u);await d.window.showTextDocument(f)}}else if(n.kind==="open_diff"&&n.left_uri&&n.right_uri){let i=se(n.left_uri,S,!1),u=se(n.right_uri,S,!1);if(!i.exists||!u.exists){d.window.showInformationMessage(`File does not exist yet: ${i.exists?u.relPath:i.relPath}`);return}await d.commands.executeCommand("vscode.diff",d.Uri.file(i.realPath),d.Uri.file(u.realPath),`${i.relPath} ↔ ${u.relPath}`)}else if(n.kind==="open_config"&&n.target_module)await zt(n.target_module);else if(n.kind==="run_task"&&n.task_id){let i=yt.lookup(n.task_id);qe(n.task_id,it(n.task_id,n.args,i))}else if(n.kind==="pick_and_run"&&n.task_id&&n.pick_arg_key&&Array.isArray(n.pick_items)){let i=await d.window.showQuickPick(n.pick_items.map(h=>({label:h.label,description:h.description,value:h.value})),{placeHolder:n.pick_placeholder||"Select option"});if(!i)return;let u={...n.args??{},[n.pick_arg_key]:i.value},f=yt.lookup(n.task_id);qe(n.task_id,it(n.task_id,u,f))}}catch(i){d.window.showErrorMessage(i instanceof Error?i.message:String(i))}};ze=Ke,t.subscriptions.push(d.commands.registerCommand("yscb._dispatchNodeCommand",Ke));let Yt="",qt="",Kt=null,Xt=null,Qt=n=>{if(!Y)return;Y.description=void 0;let i=Y.visible?"Daemon & Runtime":n;Y.title!==i&&(Y.title=i)};je=()=>{let n=Bt(y.getState(),le,J);Qt(n.collapsedTitle)};let Ce=()=>{let n=y.getState(),i=n==="ONLINE";Xt!==i&&(Xt=i,d.commands.executeCommand("setContext","yscb.daemonOnline",i));let u=Bt(n,le,J);if(Qt(u.collapsedTitle),u.text!==Yt&&(Yt=u.text,ae.text=u.text),u.tooltip!==qt){qt=u.tooltip;let f=new d.MarkdownString(u.tooltip,!0);f.isTrusted=!0,ae.tooltip=f}u.severity!==Kt&&(Kt=u.severity,ae.backgroundColor=u.severity==="error"?new d.ThemeColor("statusBarItem.errorBackground"):u.severity==="warning"?new d.ThemeColor("statusBarItem.warningBackground"):void 0)},kt=()=>{let n=j.join(g,".vscode","schemas","config"),i=new Set(["core"]);try{for(let m of me.readdirSync(n))m.endsWith(".schema.json")&&i.add(m.slice(0,-12))}catch{}let u=new Set;for(let m of r.contributes?.views??[])u.add(m.owner);for(let m of r.contributes?.status_bar??[])u.add(m.owner);for(let m of r.contributes?.diagnostics??[])u.add(m.owner);let f=new Set([...i,...u,...V]),h=Array.from(f).sort();$.setNodes(h.map(m=>{let C=fe(m),x=!C&&V.has(m),A=i.has(m),B=!C&&(u.has(m)||x);return{id:`mod:${m}`,label:m,description:x?"hidden":"",tooltip:A?`Click to open Config GUI for ${m}`:`${m} (UI module)`,icon:x?"eye-closed":"settings-gear",icon_color:x?"muted":"",command:A?{kind:"open_config",target_module:m}:null,action_ids:B?[x?"unhide_module":"hide_module"]:[],action_args:B?{hide_module:{module:m},unhide_module:{module:m}}:void 0}}))},Zt=!1,_t=()=>{},en=[],tn={latestDaemonLogUri:null,latestPerfLogUri:null},Fe=async(n,i,u)=>{H.beginSelfCall();let f=!1;try{let h=await y.callTask(n,i,u);return f=!0,h}catch(h){throw(h instanceof Error?h.message:String(h)).includes("TASK_TIMEOUT")&&(f=!0),h}finally{H.finishSelfCall(f)}},Zn=async()=>{if(y.getState()==="ONLINE")try{le=await y.queryStatus()}catch{le=null}else le=null,H.reset();le&&H.observeSnapshot(le.boot_id,le.tasks_handled)&&_t(),Ce();let n=!!(be&&be.visible);if(!Zt||Y&&Y.visible||n){if(Zt=!0,n){let i=Qn.scan();tn={latestDaemonLogUri:Lt(v,"daemon"),latestPerfLogUri:i.latestPerfLogUri},en=Dn(le?.profiler_summary,i.entries)}te=Vn(y.getState(),le,J,en,tn,S.uriMounts),ke()}};_.register("builtin:daemon",Zn,!0);let St=null,nn=new WeakSet,Xe=()=>{for(let n of Ye)n.includeGitChanges&&_.scheduleDebounced(n.viewId)},on=n=>{nn.has(n)||(nn.add(n),t.subscriptions.push(n.state.onDidChange(Xe)))},eo=async()=>{let n=d.extensions.getExtension("vscode.git");if(n)try{let u=(n.isActive?n.exports:await n.activate())?.getAPI?.(1);if(!u)return;St=u;for(let f of u.repositories??[])on(f);t.subscriptions.push(u.onDidOpenRepository(f=>{on(f),Xe()}),u.onDidCloseRepository(()=>Xe())),Xe()}catch{}},to=n=>n===7||n===1?{badge:"U",badgeColor:"green"}:n===6||n===2?{badge:"D",badgeColor:"red"}:n===3?{badge:"R",badgeColor:"blue"}:n>=12&&n<=16?{badge:"!",badgeColor:"red"}:{badge:"M",badgeColor:"yellow"},no=()=>{if(!St)return[];let n=new Map;for(let i of St.repositories??[]){let u=[...i.state.mergeChanges??[],...i.state.workingTreeChanges??[],...i.state.indexChanges??[]];for(let f of u){if(!f?.uri?.fsPath)continue;let h=j.relative(g,f.uri.fsPath).replace(/\\/g,"/");if(!(!h||h.startsWith("..")||j.isAbsolute(h))&&!n.has(h)){let m=to(f.status);n.set(h,{relPosixPath:h,...m})}}}return Array.from(n.values())},oo=n=>{let i=[];for(let u of n??[])try{let f=se(u,S,!0),h=j.relative(g,f.realPath).replace(/\\/g,"/");h&&!h.startsWith("..")&&i.push(h)}catch{}return i},ro=n=>{let i=new Set(n.item_actions.map(L=>L.id)),u=n.render_mode==="dashboard",f=n.include_git_changes===!0,h=f?oo(n.git_changes_exclude_uris):[],m=null,C=null,x=null,A=!1,B=null,w=null,M=()=>{x&&A&&C&&x.webview.postMessage({type:"viewState",payload:C})};if(u){let L={resolveWebviewView(D){x=D,A=!1,D.webview.options={enableScripts:!0},D.webview.html=Gn(Ue(),n.view_id),D.webview.onDidReceiveMessage(async X=>{if(X?.type==="ready")A=!0,M();else if(X?.type==="clickNode"&&typeof X.nodeId=="string"){let N=ee.get(n.view_id)?.get(X.nodeId);N?.command&&await Ke(N.command)}}),D.onDidChangeVisibility(()=>{_.setVisible(n.view_id,D.visible),D.visible&&M()}),D.onDidDispose(()=>{x===D&&(x=null,A=!1,_.setVisible(n.view_id,!1))}),!_.setVisible(n.view_id,D.visible)&&D.visible&&C===null&&_.triggerNow(n.view_id)}};t.subscriptions.push(d.window.registerWebviewViewProvider(n.view_id,L,{webviewOptions:{retainContextWhenHidden:!1}}))}else B=new gt(i),w=d.window.createTreeView(n.view_id,{treeDataProvider:B}),t.subscriptions.push(B,w),w.onDidChangeVisibility(L=>_.setVisible(n.view_id,L.visible));Ye.push({owner:n.owner,viewId:n.view_id,includeGitChanges:f,clearView:()=>{B&&w?(B.setNodes([]),w.message=void 0):(ee.delete(n.view_id),C={header_card:null,nodes:[],empty_message:"",context_map:{}},M())},resetDedup:()=>{m=null}});let U=`yscb.viewCache.${n.view_id}`,ne=async()=>{let L=null,D=!1;if(y.getState()==="ONLINE")try{let I=await Fe(n.provider_task,{},{priority:"background",allowConditional:!1}),oe=xe(I);oe&&typeof oe=="object"&&!Array.isArray(oe)&&(L=oe,D=!0)}catch(I){e.appendLine(`[view:${n.view_id}] ${I instanceof Error?I.message:String(I)}`)}else n.offline_snapshot_uri&&(L=It(n.offline_snapshot_uri,S,I=>e.appendLine(`[view:${n.view_id}] ${I}`)));if(!fe(n.owner)&&V.has(n.owner))return;L||(L=t.workspaceState.get(U)??null);let De=L?$n(L):[],X=f?Bn(De,jn(no(),h)):De,N={header_card:L?.header_card??null,nodes:X,empty_message:L?.empty_message??""},P=JSON.stringify(N);if(P!==m){if((D||n.offline_snapshot_uri)&&L)try{await t.workspaceState.update(U,L)}catch(I){e.appendLine(`[view:${n.view_id}] cache persist failed: ${I instanceof Error?I.message:String(I)}`)}if(m=P,u){let I=Un(N.header_card,X);ee.set(n.view_id,I);let oe={};for(let[Ve,de]of I.entries()){let We=Ln(n.view_id,Ve,de,i);We&&(oe[Ve]=We)}C={...N,context_map:oe},M()}else B&&w&&(B.setNodes(X),w.message=X.length===0&&L?.empty_message?L.empty_message:void 0)}};_.register(n.view_id,ne,u?!1:!!w?.visible);let ce=(L,D)=>{t.subscriptions.push(d.commands.registerCommand(L,async De=>{let X=Z(De);if(D.confirm_message&&await d.window.showWarningMessage(D.confirm_message,{modal:!0},"Confirm")!=="Confirm")return;let N={...D.default_args,...X?.action_args?.[D.id]??{}};if(D.local_command){let P=typeof N.target_uri=="string"&&N.target_uri.trim()?N.target_uri.trim():pe(X)?.uri,I=typeof N.line=="number"?N.line:X?.command?.line;await Se(D.local_command,P,I);return}if(D.task_id){if(D.security_tier==="safe"&&!D.interactive_tty&&!D.confirm_message&&!D.run_in_terminal&&y.getState()==="ONLINE")try{let P=await Fe(D.task_id,N,{priority:"foreground",allowConditional:!1});if(P.ok!==!0){let I=P.error&&typeof P.error=="object"&&!Array.isArray(P.error)?P.error:null;throw new Error(typeof I?.message=="string"?I.message:`Action '${D.title}' failed.`)}_.triggerNow(n.view_id);for(let I of wt)I.owner===n.owner&&_.triggerNow(I.providerId);for(let I of vt)I.owner===n.owner&&_.triggerNow(I.providerId);return}catch(P){d.window.showErrorMessage(P instanceof Error?P.message:String(P));return}qe(D.task_id,it(D.task_id,N,D))}}))};for(let L of n.header_actions)ce(`yscb.action.${n.owner}.${n.id}.hdr.${L.id}`,L);for(let L of n.item_actions)ce(`yscb.action.${n.owner}.${n.id}.item.${L.id}`,L)};for(let n of r.contributes?.views??[])ro(n);for(let n of r.contributes?.status_bar??[]){let i=n.alignment==="right"?d.StatusBarAlignment.Right:d.StatusBarAlignment.Left,u=d.window.createStatusBarItem(i,n.priority);t.subscriptions.push(u),vt.push({owner:n.owner,providerId:`sb:${n.id}`,item:u}),_.register(`sb:${n.id}`,async()=>{let f=null;if(y.getState()==="ONLINE")try{let h=await Fe(n.provider_task,{},{priority:"background",allowConditional:!1}),m=xe(h);m&&typeof m=="object"&&!Array.isArray(m)&&(f=m)}catch(h){e.appendLine(`[sb:${n.id}] ${h instanceof Error?h.message:String(h)}`),f=null}else n.offline_snapshot_uri&&(f=It(n.offline_snapshot_uri,S,h=>e.appendLine(`[sb:${n.id}] ${h}`)));if(!fe(n.owner)&&V.has(n.owner)){u.hide();return}if(!f||!f.visible){u.hide();return}u.text=f.text,u.tooltip=f.tooltip,u.backgroundColor=f.severity==="error"?new d.ThemeColor("statusBarItem.errorBackground"):f.severity==="warning"?new d.ThemeColor("statusBarItem.warningBackground"):void 0,u.command=f.command?{command:"yscb._dispatchNodeCommand",title:f.text,arguments:[f.command]}:void 0,u.show()})}for(let n of r.contributes?.diagnostics??[]){let i=d.languages.createDiagnosticCollection(`yscb.${n.id}`);t.subscriptions.push(i),wt.push({owner:n.owner,providerId:`diag:${n.id}`,col:i}),_.register(`diag:${n.id}`,async()=>{if(y.getState()==="ONLINE")try{let u=await Fe(n.provider_task,{},{priority:"background",allowConditional:!1}),f=xe(u),h=Je(f,"data")??f;if(!fe(n.owner)&&V.has(n.owner)){i.clear();return}if(i.clear(),!h||!Array.isArray(h.items))return;let m=new Map,C=new Map;for(let x of h.items){let A=C.get(x.file_uri);if(A===void 0){try{A=se(x.file_uri,S,!0).realPath}catch(ce){e.appendLine(`[diag:${n.id}] Skipped invalid URI '${x.file_uri}': ${ce instanceof Error?ce.message:String(ce)}`),A=null}C.set(x.file_uri,A)}if(A===null)continue;let B=Math.max(0,(x.line??1)-1),w=Math.max(0,(x.column??1)-1),M=x.severity==="warning"?d.DiagnosticSeverity.Warning:x.severity==="info"?d.DiagnosticSeverity.Information:d.DiagnosticSeverity.Error,U=new d.Diagnostic(new d.Range(B,w,B,w+1),x.message,M);U.code=x.code;let ne=m.get(A)??[];ne.push(U),m.set(A,ne)}for(let[x,A]of m.entries())i.set(d.Uri.file(x),A)}catch(u){e.appendLine(`[diag:${n.id}] ${u instanceof Error?u.message:String(u)}`)}})}Te=()=>{let n=new Set;for(let i of Ye){let u=!fe(i.owner)&&V.has(i.owner);n.has(i.owner)||(n.add(i.owner),d.commands.executeCommand("setContext",`yscb.hidden.${i.owner}`,u)),_.setSuspended(i.viewId,u),u&&(i.resetDedup(),i.clearView())}for(let i of vt){let u=!fe(i.owner)&&V.has(i.owner);_.setSuspended(i.providerId,u),u&&i.item.hide()}for(let i of wt){let u=!fe(i.owner)&&V.has(i.owner);_.setSuspended(i.providerId,u),u&&i.col.clear()}kt()};let rn=(n,i)=>{let u=n?.action_args?.[i?"hide_module":"unhide_module"]?.module??(n?.id?.startsWith("mod:")?n.id.slice(4):void 0);if(!u||fe(u))return;let f;try{f=Fn(Array.from(V),u,i)}catch(m){d.window.showErrorMessage(m instanceof Error?m.message:String(m));return}V=new Set(f),Te();let h=++Be;Me+=1,Ht=Ht.then(async()=>{h===Be&&(await Jt({modId:"vscode-support",key:"hidden_modules",typedValue:f,local:!0,isSecret:!1,rpc:y,headless:F}),_e=new Set(f))}).catch(m=>{h===Be&&(V=new Set(_e),Te()),d.window.showErrorMessage(m instanceof Error?m.message:String(m))}).finally(()=>{Me=Math.max(0,Me-1)})},Ct=async n=>{let i=Lt(v,n);if(!i){d.window.showInformationMessage(`No .jsonl log file found yet under cache://logs/${n}/.`);return}await Ke({kind:"open_file",target_uri:i})},Oe=null,so=()=>{if(Oe){Oe.show(!1);return}let n="\x1B[36myscb>\x1B[0m ",i=new d.EventEmitter,u=new ct(v),f=new lt,h=[],m=0,C="",x=!1,A=null,B=[],w=null,M=null,U=!1,ne=()=>{i.fire(`\r\x1B[2K${n}${C}`)},ce=N=>{if(!f.isSelfPid(N.pid)&&!(!x&&N.caller_mode==="event")){if(A){B.push(N);return}i.fire(`\r\x1B[2K${$t(N)}${n}${C}`)}},L=()=>{if(B.length===0)return;let N=B;B=[];for(let P of N)!f.isSelfPid(P.pid)&&(x||P.caller_mode!=="event")&&i.fire($t(P))},D=()=>{if(!U){f.prune();for(let N of u.pollNewRecords())ce(N)}},De=N=>{let P=N.trim();if(i.fire(`\r
`),!P){i.fire(n);return}if((h.length===0||h[h.length-1]!==P)&&(h.push(P),h.length>100&&h.shift()),m=h.length,P==="clear"||P===":clear"){i.fire(`\x1B[2J\x1B[H${n}`);return}if(P===":events"){x=!x,i.fire(`\x1B[90mBackground [EVENT] logs: ${x?"ON":"OFF"}\x1B[0m\r
${n}`);return}if(P===":help"){i.fire(["\x1B[1mYSCB Console Commands:\x1B[0m",`  <mod> <cmd> [args...]   Run any yscb command directly (e.g. 'aw plan status', 'ast grep "foo"')`,"  :events                 Toggle background [EVENT] activity lines (currently "+(x?"ON":"OFF")+")","  clear / :clear / Ctrl+L Clear screen","  Ctrl+C                  Cancel running command or clear line",""].join(`\r
`)+n);return}let I=Pn(P);if(I.error){i.fire(`\x1B[31m${I.error}\x1B[0m\r
${n}`);return}if(I.argv.length===0){i.fire(n);return}let oe;try{oe=R()}catch(z){i.fire(`\x1B[31m${z instanceof Error?z.message:String(z)}\x1B[0m\r
${n}`);return}let Ve=Dt(process.env,r.agent_env_prefixes??[]);Ve.TERM="xterm-256color";let de=Kn.spawn(oe.executable,[...oe.launcherFlags,E,...I.argv],{cwd:k,shell:!1,windowsHide:!0,env:Ve,stdio:["ignore","pipe","pipe"]});A=de,f.trackStart(de.pid);let We=new Gt.StringDecoder("utf8"),fn=new Gt.StringDecoder("utf8"),et=z=>{!U&&z&&i.fire(z.replace(/\r?\n/g,`\r
`))};de.stdout?.on("data",z=>et(We.write(z))),de.stderr?.on("data",z=>et(fn.write(z)));let mn=(z,hn)=>{if(A===de){if(f.trackExit(de.pid),U){A=null;return}et(We.end()),et(fn.end()),hn?i.fire(`\x1B[31m${hn}\x1B[0m\r
`):z&&z!==0&&i.fire(`\x1B[90m[exit ${z}]\x1B[0m\r
`);try{D()}finally{A=null}L(),i.fire(n)}};de.on("error",z=>mn(1,`Spawn error: ${z.message}`)),de.on("close",z=>mn(z))},X={onDidWrite:i.event,open:()=>{u.seedToCurrentEof();let N=j.join(v,".cache","logs","perf");w=d.workspace.createFileSystemWatcher(new d.RelativePattern(N,"*.jsonl")),w.onDidCreate(D),w.onDidChange(D),M=setInterval(D,500),i.fire(`\x1B[1mYS-Codebase Console & Live Activity Stream\x1B[0m \x1B[90m(type '<mod> <cmd>' or ':help')\x1B[0m\r
${n}`)},close:()=>{U=!0,M&&clearInterval(M),M=null,w?.dispose(),w=null,A&&(A.kill(),A=null),i.dispose(),Oe=null},handleInput:N=>{if(A){N===""&&(i.fire(`^C\r
`),A.kill("SIGINT"));return}if(N==="\r"){let P=C;C="",De(P)}else if(N==="")C="",i.fire(`^C\r
${n}`);else if(N==="\f")i.fire(`\x1B[2J\x1B[H${n}${C}`);else if(N===""||N==="\b"){let P=Array.from(C);P.length>0&&(P.pop(),C=P.join(""),ne())}else if(N==="\x1B[A")h.length>0&&m>0&&(m-=1,C=h[m],ne());else if(N==="\x1B[B")m<h.length-1?(m+=1,C=h[m]):(m=h.length,C=""),ne();else if(!N.startsWith("\x1B")){let P=N.replace(/[\r\n\x00-\x1f\x7f]/g,"");P&&(C+=P,i.fire(P))}}};Oe=d.window.createTerminal({name:"YSCB Console",pty:X}),Oe.show(!1)};t.subscriptions.push({dispose:()=>Oe?.dispose()});let sn=(n,i)=>typeof n.message=="string"?n.message:typeof n.error=="string"?n.error:typeof n.error?.message=="string"?String(n.error.message):i;t.subscriptions.push(d.commands.registerCommand("yscb.startDaemon",async()=>{if(!J){J="starting",Ce();try{await F.run(["--json","daemon","start"],!1),y.tryConnectFromDisk(!0)}catch(n){d.window.showErrorMessage(n instanceof Error?n.message:String(n))}finally{J=null,Ce()}}}),d.commands.registerCommand("yscb.reloadDaemon",async()=>{if(!(y.getState()!=="ONLINE"||J)){J="reloading",Ce();try{let n=await y.sendControl("control_reload",{modules:[]});if(n.ok===!1)throw new Error(sn(n,"Daemon reload rejected."))}catch(n){d.window.showErrorMessage(n instanceof Error?n.message:String(n))}finally{J=null,Ce(),_.triggerNow("builtin:daemon")}}}),d.commands.registerCommand("yscb.stopDaemon",async()=>{if(!(y.getState()!=="ONLINE"||J)){J="stopping",Ce();try{let n=await y.sendControl("control_stop",{force:!1});if(n.ok===!1)throw new Error(sn(n,"Daemon stop rejected."))}catch(n){d.window.showErrorMessage(n instanceof Error?n.message:String(n))}finally{J=null,Ce()}}}),d.commands.registerCommand("yscb.refreshAll",()=>{y.tryConnectFromDisk(!0),Ze()}),d.commands.registerCommand("yscb.openConfigGui",async()=>{let n=await d.window.showInputBox({prompt:"Module ID to configure",value:"core"});n&&n.trim()&&await zt(n.trim())}),d.commands.registerCommand("yscb.openConsole",so),d.commands.registerCommand("yscb.syncWorkspace",()=>qe("vscode.sync",["vscode","sync"])),d.commands.registerCommand("yscb.openLatestDaemonLog",()=>Ct("daemon")),d.commands.registerCommand("yscb.hideModule",n=>rn(n,!0)),d.commands.registerCommand("yscb.unhideModule",n=>rn(n,!1)),d.commands.registerCommand("yscb.node.openInEditor",n=>{let i=Z(n);return Se("open_file",pe(i)?.uri,i?.command?.line)}),d.commands.registerCommand("yscb.node.openPreview",n=>Se("open_preview",pe(Z(n))?.uri)),d.commands.registerCommand("yscb.node.openPreviewSide",n=>Se("open_preview_side",pe(Z(n))?.uri)),d.commands.registerCommand("yscb.node.revealInExplorer",n=>Se("reveal_in_explorer",pe(Z(n))?.uri)),d.commands.registerCommand("yscb.node.copyRelativePath",n=>Se("copy_relative_path",pe(Z(n))?.uri)),d.commands.registerCommand("yscb.node.copyPath",n=>Se("copy_path",pe(Z(n))?.uri)),d.commands.registerCommand("yscb.daemonStatusBarMenu",async()=>{let n=y.getState()==="ONLINE",i=[{label:"$(dashboard) Focus Daemon & Runtime View",description:"Open YS-Codebase sidebar",action:"focus"},...n?[{label:"$(refresh) Reload Daemon",description:"Gracefully reload workspace modules",action:"reload"},{label:"$(debug-stop) Stop Daemon",description:"Shut down workspace daemon",action:"stop"}]:[{label:"$(play) Start Daemon",description:"Wake workspace daemon",action:"start"}],{label:"$(sync) Refresh All Views",description:"Re-query daemon and active views",action:"refresh"},{label:"$(output) Open Latest Daemon Log",description:"cache://logs/daemon/*.jsonl",action:"daemon_log"},{label:"$(graph-line) Open Latest Perf Trace",description:"cache://logs/perf/*.jsonl",action:"perf_log"}],u=await d.window.showQuickPick(i,{placeHolder:`YS-Codebase Daemon (${y.getState()})`});u&&(u.action==="focus"?await d.commands.executeCommand("workbench.view.extension.yscb-explorer"):u.action==="start"?await d.commands.executeCommand("yscb.startDaemon"):u.action==="reload"?await d.commands.executeCommand("yscb.reloadDaemon"):u.action==="stop"?await d.commands.executeCommand("yscb.stopDaemon"):u.action==="refresh"?await d.commands.executeCommand("yscb.refreshAll"):u.action==="daemon_log"?await Ct("daemon"):u.action==="perf_log"&&await Ct("perf"))}));let Qe=d.workspace.createFileSystemWatcher(new d.RelativePattern(j.dirname(O),"daemon.json")),Et=()=>y.tryConnectFromDisk();Qe.onDidCreate(Et),Qe.onDidChange(Et),Qe.onDidDelete(Et),t.subscriptions.push(Qe);let an=(n,i)=>{if(n.size!==i.size)return!1;for(let u of n)if(!i.has(u))return!1;return!0},Nt=d.workspace.createFileSystemWatcher(new d.RelativePattern(o,"yscb-workspace.json")),ln=()=>{W.invalidate(),yt.invalidate();let n=Re(s);if(Me===0&&n&&Array.isArray(n.hidden_modules)){let i=new Set(n.hidden_modules.filter(u=>typeof u=="string"));_e=new Set(i),an(V,i)||(V=i,Te())}b(n)};Nt.onDidCreate(ln),Nt.onDidChange(ln),t.subscriptions.push(Nt);let io=j.join(g,".vscode","schemas","config"),Pt=d.workspace.createFileSystemWatcher(new d.RelativePattern(io,"*.schema.json"));Pt.onDidCreate(()=>kt()),Pt.onDidDelete(()=>kt()),t.subscriptions.push(Pt);let cn=new Map,Tt=(n,i)=>{for(let u of i??[]){let f=cn.get(u);if(f){f.add(n);continue}f=new Set([n]),cn.set(u,f);let h=u.includes(".cache"),m=h?kn(u,v):null,C=m?new d.RelativePattern(m.baseDir,m.pattern):new d.RelativePattern(a,u),x=d.workspace.createFileSystemWatcher(C),A=B=>{let w=j.relative(g,B.fsPath).replace(/\\/g,"/");if(!On(w,r.yscb_root_rel,h))for(let M of f)_.scheduleDebounced(M)};x.onDidCreate(A),x.onDidChange(A),x.onDidDelete(A),t.subscriptions.push(x)}};for(let n of r.contributes?.views??[])Tt(n.view_id,n.watch_globs);for(let n of r.contributes?.status_bar??[])Tt(`sb:${n.id}`,n.watch_globs);for(let n of r.contributes?.diagnostics??[])Tt(`diag:${n.id}`,n.watch_globs);let dn=[],un=n=>{if(n.realPath)try{let i=me.lstatSync(n.realPath);return i.isSymbolicLink()?ut(n.uri,S):i.isFile()?`${i.mtimeMs}:${i.size}`:null}catch{return null}return ut(n.uri,S)},pn=(n,i,u)=>{if(!u)return;let f=null;try{f=se(u,S,!0).realPath}catch{f=null}let h={owner:n,providerId:i,uri:u,realPath:f,lastStat:ut(u,S)};if(dn.push(h),!!f)try{let m=d.workspace.createFileSystemWatcher(new d.RelativePattern(j.dirname(f),j.basename(f))),C=()=>{h.lastStat=un(h),y.getState()!=="ONLINE"&&_.scheduleDebounced(i)};m.onDidCreate(C),m.onDidChange(C),m.onDidDelete(C),t.subscriptions.push(m)}catch{}};for(let n of r.contributes?.views??[])pn(n.owner,n.view_id,n.offline_snapshot_uri);for(let n of r.contributes?.status_bar??[])pn(n.owner,`sb:${n.id}`,n.offline_snapshot_uri);_t=()=>{for(let n of r.contributes?.views??[])_.triggerNow(n.view_id);for(let n of r.contributes?.status_bar??[])_.triggerNow(`sb:${n.id}`);for(let n of r.contributes?.diagnostics??[])_.triggerNow(`diag:${n.id}`)};let Ze=()=>{_.triggerNow("builtin:daemon"),_t()},ao=async()=>{if(Me>0||y.getState()!=="ONLINE")return;let n=Be;try{let i=await Fe("core.config.get",{module:"vscode-support",key:"hidden_modules"},{priority:"background",allowConditional:!1});if(Me>0||Be!==n)return;let u=xe(i),f=Je(u,"data")?.value;if(Array.isArray(f)){let h=new Set(f.filter(m=>typeof m=="string"));_e=new Set(h),an(V,h)||(V=h,Te())}}catch{}};y.onStateChange(()=>{let n=y.getState();if((J==="starting"&&n==="ONLINE"||J==="stopping"&&n==="SLEEPING")&&(J=null),n==="CONNECTING"){Ce();return}n==="ONLINE"&&ao(),Ze()}),t.subscriptions.push(d.window.onDidChangeWindowState(n=>{n.focused&&(y.tryConnectFromDisk(!1),Ze())}));let lo=Math.max(500,Math.min(3e4,r.status_poll_ms||2e3)),$e=0,co=setInterval(()=>{let n=y.getState(),i=d.window.state.focused;if(n==="ONLINE"){i?($e=0,_.triggerNow("builtin:daemon")):($e+=1,$e%2===0&&_.triggerNow("builtin:daemon"));return}if(n==="SLEEPING"){if(i)$e=0;else if($e+=1,$e%3!==0)return;y.tryConnectFromDisk(!1);for(let u of dn){if(!fe(u.owner)&&V.has(u.owner))continue;let f=un(u);f!==u.lastStat&&(u.lastStat=f,_.triggerNow(u.providerId))}}},lo);t.subscriptions.push({dispose:()=>clearInterval(co)}),Te(),Ye.some(n=>n.includeGitChanges)&&eo(),y.tryConnectFromDisk(),Ze()}function Wo(){}0&&(module.exports={activate,deactivate});
