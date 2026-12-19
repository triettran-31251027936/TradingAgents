'use strict';
const $=id=>document.getElementById(id);
const api=(action,payload={})=>window.tradingAgents.request(action,payload);
const state={page:'analysis',config:{},history:[],roleReports:{},roleStates:{},selectedRole:'Portfolio Manager',report:null,reportId:null,analysisReportId:null,busy:false,action:null,started:0,events:0,llms:0,tools:0,authAttempt:null,modelCatalog:{},executionModels:null,deepseekConfigured:false,routingDraft:null,routingPresets:{}};
const providerNames={agy_cli:'Antigravity CLI',codex_cli:'Codex CLI',deepseek:'DeepSeek API',chatgpt:'ChatGPT Subscription'};
const groups=[
 ['01','Analyst Team',['Market Analyst','Sentiment Analyst','News Analyst','Fundamentals Analyst']],
 ['02','Research Team',['Bull Researcher','Bear Researcher','Research Manager']],
 ['03','Trading Team',['Trader']],
 ['04','Risk Management',['Aggressive Analyst','Conservative Analyst','Neutral Analyst']],
 ['05','Portfolio Management',['Portfolio Manager']],
 ['06','Memory & Reflection',['Memory Log']]
];
const nativeGroups=[['01','Nghiên cứu',['Equity Research','Macro Strategy','Quant Research','Risk']],['02','Tổng hợp',['TradingAgents Synthesis']],['03','Quản lý danh mục',['Portfolio Manager']]];
function nativeDraft(){
 const ticker=$('ticker').value.trim().toUpperCase();
 const vn=state.config.desktop_vietnam?.enabled&&$('asset-type').value==='stock'&&(/^[A-Z][A-Z0-9]{2}$/.test(ticker)||ticker.endsWith('.VN'));
 return !!(vn&&$('save-report-flag').checked&&!$('portfolio').value.trim());
}
function syncEngine(){
 const field=$('analysis-engine'),eligible=nativeDraft();
 field.options[0].textContent=eligible?'Tự động · v1.0.3':'Tự động · Tranh luận';
 field.options[1].disabled=!eligible;
 if(!eligible&&field.value==='native')field.value='auto';
 const native=eligible&&field.value!=='classic';
 $('engine-note').textContent=native?'Cổ phiếu Việt Nam · 4 chuyên viên, tổng hợp và quản lý danh mục.':'Luồng tranh luận · v1.0.3 cần mã Việt Nam, lưu báo cáo và dùng danh mục ảo của ứng dụng.';
 for(const element of [document.querySelector('#analysis-form fieldset'),document.querySelector('#analysis-form .config-summary'),$('portfolio').closest('details')])element.hidden=native;
 return native;
}
function nativeReport(report){return report?.execution?.mode==='native_review'||!!report?.integration?.native_research;}
function workflowGroups(){
 const draft=syncEngine();
 return (state.analysisReportId?state.savedNative:draft)?nativeGroups:groups;
}
function draftModel(role){
 if(!nativeDraft()||$('analysis-engine').value==='classic')return state.config.desktop_role_models?.[role];
 if(['TradingAgents Synthesis','Portfolio Manager'].includes(role))return state.config.desktop_role_models?.['Portfolio Manager']||state.nativeModels?.[role];
 return state.nativeModels?.[role];
}
function editDraft(){
 if(state.busy)return;
 state.analysisReportId=null;state.roleReports={};state.roleStates={};state.executionModels=null;
 $('current-full-report').disabled=true;
 $('flow-caption').textContent='Chọn mã và ngày để bắt đầu phân tích.';
 selectRole(syncEngine()?'Equity Research':'Market Analyst');
}
for(const id of ['analysis-engine','asset-type','save-report-flag','ticker','portfolio']){
 $(id).addEventListener(['ticker','portfolio'].includes(id)?'input':'change',editDraft);
}
const sections={market:'Market Analyst',sentiment:'Sentiment Analyst',news:'News Analyst',fundamentals:'Fundamentals Analyst',bull:'Bull Researcher',bear:'Bear Researcher',manager:'Research Manager',trader:'Trader',aggressive:'Aggressive Analyst',conservative:'Conservative Analyst',neutral:'Neutral Analyst',decision:'Portfolio Manager',memory:'Memory Log'};
const titles={evidence:['Dữ liệu & quyết định','DỮ LIỆU'],paper:['Danh mục tiền ảo','TIỀN ẢO'],analysis:['Phân tích thị trường','PHÂN TÍCH'],reports:['Thư viện báo cáo','BÁO CÁO'],backtest:['Đánh giá chiến lược','BACKTEST'],memory:['Memory & phản tư','MEMORY'],settings:['Mô hình & dữ liệu','CẤU HÌNH']};
function node(tag,className,text){const el=document.createElement(tag);if(className)el.className=className;if(text!==undefined)el.textContent=String(text);return el;}
function notice(message,kind='error'){const box=$('notice');box.textContent=message;box.className='notice '+kind;box.hidden=false;}
function clearNotice(){$('notice').hidden=true;}
function guard(fn){return async(...args)=>{try{await fn(...args);}catch(error){notice(error.message||String(error));}};}
function navigate(page){if(!titles[page])return;if(state.page==='paper'&&page!=='paper')window.PaperMarket?.stop();state.page=page;document.querySelector('main').scrollTop=0;document.querySelectorAll('.page').forEach(x=>x.hidden=x.id!=='page-'+page);document.querySelectorAll('[data-page]').forEach(x=>x.classList.toggle('selected',x.dataset.page===page));$('page-title').textContent=titles[page][0];$('breadcrumb').textContent=titles[page][1];clearNotice();if(page==='memory')refreshMemory().catch(e=>notice(e.message));if(page==='reports')renderHistory();if(page==='settings'){refreshSubscription().catch(()=>{$('subscription-status').textContent='Chưa xác minh';});refreshDeepSeek().catch(()=>{$('deepseek-key-status').textContent='Chưa xác minh khóa';});}if(page==='evidence')renderEvidence();if(page==='paper')refreshPaper().catch(e=>notice(e.message));}
function renderWorkflow(){syncRolePicker();if($('metric-reports'))$('metric-reports').textContent='Vai trò có báo cáo: '+Object.keys(state.roleReports).length;const container=$('workflow');container.replaceChildren();for(const [number,title,roles]of workflowGroups()){const group=node('div','team-group');const heading=node('div','team-heading');heading.append(node('span','team-number',number),node('span','',title));group.append(heading);for(const role of roles){const status=state.roleStates[role]||'pending';const incomplete=!(state.busy&&state.action==='analyze')&&!!state.report?.integration?.report_quality?.incomplete_roles?.[role];const button=node('button','role-button '+status+(incomplete?' incomplete':''));button.type='button';const saved=state.analysisReportId&&!(state.busy&&state.action==='analyze');const recorded=saved?state.executionModels?.[role]:null;const assignment=saved?(recorded?{provider:recorded.provider?.replace('-','_'),model:recorded.requested_model}:null):draftModel(role);if(assignment)button.title=(providerNames[assignment.provider]||assignment.provider)+' · '+assignment.model;button.classList.toggle('active',role===state.selectedRole);button.append(node('span','role-dot'),node('span','role-label',role),...(assignment?[node('span','role-provider',assignment.provider==='codex_cli'?'Codex':assignment.provider==='deepseek'?'DeepSeek':assignment.provider==='agy_cli'?'Neon':assignment.provider)]:[]),node('span','role-state',incomplete?'Chưa đầy đủ':status==='failed'?'Lỗi':status==='cancelled'?'Đã dừng':(status==='completed'?'Hoàn tất':status==='running'?'Đang chạy':state.busy?'Chờ':state.analysisReportId?'Chưa lưu':'Chưa chạy')));button.onclick=()=>selectRole(role,true);group.append(button);}container.append(group);}}
function selectRole(role,reveal=false){state.selectedRole=role;renderWorkflow();const report=state.roleReports[role];$('current-role-title').textContent=role;$('current-role-detail').textContent=report?(report.detail||'Báo cáo từ TradingAgents'):(state.busy?'Báo cáo sẽ hiển thị ngay khi vai trò này hoàn thành.':'Chọn báo cáo đã lưu hoặc bắt đầu phân tích mới.');$('current-document').replaceChildren();$('current-document').scrollTop=0;if(report){$('current-document').innerHTML=report.html;if(role==='Portfolio Manager'&&!state.busy){const summary=executionSummary(state.report?.integration);if(summary)$('current-document').prepend(summary);}}else{const empty=node('div','empty-state');empty.append(node('h2','',state.busy?'Đang chờ kết quả':'Chưa có kết quả cho role này'),node('p','',state.busy?'Bạn có thể đọc các role đã hoàn tất trong lúc phần còn lại tiếp tục.':'Nội dung báo cáo chỉ xuất hiện sau khi TradingAgents tạo kết quả.'));$('current-document').append(empty);}$('current-full-report').disabled=!state.analysisReportId;if(reveal){const main=document.querySelector('main'),panel=document.querySelector('.current-report');main.scrollTop=Math.max(0,main.scrollTop+panel.getBoundingClientRect().top-main.getBoundingClientRect().top-12);}}
function eventLog(kind,message){const log=$('event-log');if(!state.events)log.replaceChildren();state.events++;const row=node('div','event-row '+kind);row.append(node('time','',new Date().toLocaleTimeString('vi-VN',{hour:'2-digit',minute:'2-digit',second:'2-digit'})));const text=node('div');text.append(node('small','',kind==='warning'?'Nguồn dữ liệu':kind==='error'?'Lỗi':kind==='tool'?'Công cụ':kind==='model'?'Mô hình':'Tiến trình'),node('p','',message));row.append(text);log.append(row);while(log.children.length>300)log.firstElementChild.remove();log.scrollTop=log.scrollHeight;}
function setBusy(busy,action=null){state.busy=busy;state.action=action;for(const field of document.querySelectorAll('#analysis-form input,#analysis-form select,#analysis-form textarea,#backtest-form input,#backtest-form select,#backtest-form textarea'))field.disabled=busy;for(const id of ['preset-cli','preset-codex-deepseek','preset-inherit'])$(id).disabled=busy;if(!busy){document.querySelector('#analysis-form input[value=fundamentals]').disabled=$('asset-type').value==='crypto';document.querySelector('.bt-analysts input[value=fundamentals]').disabled=$('bt-asset').value==='crypto';$('html-report-flag').disabled=!$('save-report-flag').checked;}$('run-button').disabled=busy;$('backtest-button').disabled=busy;$('settle-button').disabled=busy;$('settle-all-button').disabled=busy;$('save-settings').disabled=busy;$('save-json').disabled=busy;$('clear-checkpoints').disabled=busy;$('save-routing').disabled=busy;$('save-deepseek-key').disabled=busy;$('test-deepseek').disabled=busy;$('remove-deepseek-key').disabled=busy;$('use-codex').disabled=busy;$('use-deepseek').disabled=busy;$('subscription-login').disabled=busy;$('subscription-use').disabled=busy;$('subscription-logout').disabled=busy;$('cancel-button').hidden=!busy;$('bt-cancel').hidden=!(busy&&action==='backtest');if($('subscription-cancel'))$('subscription-cancel').hidden=!(busy&&action==='subscription_login');$('run-badge').textContent=busy?'Đang chạy':'Sẵn sàng';$('run-badge').className='badge'+(busy?' running':'');$('top-status').textContent=busy?(action==='backtest'?'Backtest đang chạy':action==='subscription_login'?'Đang đăng nhập ChatGPT':'TradingAgents đang nghiên cứu'):'Không gian nghiên cứu TradingAgents';}
function portfolio(){const text=$('portfolio').value.trim();return text?JSON.parse(text):null;}
function analysisPayload(){const native=syncEngine();const chosen=native?['market','social','news','fundamentals']:[...document.querySelectorAll('#analysis-form .analyst-options input:checked')].filter(x=>!x.disabled).map(x=>x.value);if(!chosen.length)throw new Error('Chọn ít nhất một analyst.');return {analysis_engine:$('analysis-engine').value,ticker:$('ticker').value.trim(),date:$('trade-date').value,asset_type:$('asset-type').value,analysts:chosen,portfolio:portfolio(),save:$('save-report-flag').checked,html:$('html-report-flag').checked,show:$('show-report-flag').checked};}
async function launch(action,payload){clearNotice();if(state.busy)throw new Error('Một tác vụ đang chạy.');state.started=Date.now();state.llms=0;state.tools=0;setBusy(true,action);try{await api('start',{action,payload});}catch(error){setBusy(false);throw error;}}
async function startAnalysis(event){event?.preventDefault();const payload=analysisPayload();state.roleReports={};state.roleStates={};state.report=null;state.reportId=null;state.analysisReportId=null;state.selectedRole=syncEngine()?'Equity Research':'Market Analyst';renderWorkflow();selectRole(state.selectedRole);$('flow-caption').textContent=payload.ticker+' · '+payload.date;await launch('analyze',payload);selectRole(state.selectedRole);eventLog('progress','Bắt đầu phân tích '+payload.ticker+' — '+payload.date);}
function updateConfigUI(){state.routingDraft=null;const cfg=state.config;$('cfg-provider').value=cfg.llm_provider||'codex_cli';$('cfg-language').value=cfg.output_language||'Vietnamese';$('cfg-quick-provider').value=cfg.quick_think_provider||'';$('cfg-deep-provider').value=cfg.deep_think_provider||'';$('cfg-quick-model').value=cfg.quick_think_llm||'';$('cfg-deep-model').value=cfg.deep_think_llm||'';$('cfg-debate').value=cfg.max_debate_rounds;$('cfg-risk').value=cfg.max_risk_discuss_rounds;$('cfg-checkpoint').checked=!!cfg.checkpoint_enabled;$('config-json').value=JSON.stringify(cfg,null,2);$('quick-summary').textContent=(cfg.quick_think_provider||cfg.llm_provider)+' / '+cfg.quick_think_llm;$('deep-summary').textContent=(cfg.deep_think_provider||cfg.llm_provider)+' / '+cfg.deep_think_llm;$('checkpoint-summary').textContent=cfg.checkpoint_enabled?'Bật':'Tắt';$('provider-note').textContent=cfg.llm_provider==='chatgpt'?'ChatGPT Subscription':cfg.llm_provider==='codex_cli'?'Codex CLI':cfg.llm_provider;const labels={core_stock_apis:'Giá & khối lượng',technical_indicators:'Chỉ báo kỹ thuật',fundamental_data:'Dữ liệu cơ bản',news_data:'Tin tức',macro_data:'Vĩ mô',prediction_markets:'Thị trường dự đoán'};const fields=$('vendor-fields');fields.replaceChildren();for(const [key,value]of Object.entries(cfg.data_vendors||{})){const label=node('label','',labels[key]||key);const input=node('input');input.dataset.vendor=key;input.value=value;label.append(input);fields.append(label);}renderRouting();$('cfg-vietnam').checked=!!cfg.desktop_vietnam?.enabled;$('cfg-paper').checked=!!cfg.desktop_vietnam?.paper_enabled;$('cfg-usage').checked=!!cfg.desktop_usage?.enabled;$('cfg-paid-budget').checked=!!cfg.desktop_budget?.enabled;$('cfg-paid-requests').value=cfg.desktop_budget?.deepseek_max_requests??1;$('cfg-paid-output').value=cfg.desktop_budget?.deepseek_max_output_tokens??1024;$('cfg-paid-backtest').checked=!!cfg.desktop_budget?.deepseek_in_backtest;const counts={};for(const spec of Object.values(cfg.desktop_role_models||{}))counts[spec.provider]=(counts[spec.provider]||0)+1;$('routing-budget-summary').textContent='Lượt chạy kế tiếp: Codex '+(counts.codex_cli||0)+' · DeepSeek '+(counts.deepseek||0)+' · Antigravity '+(counts.agy_cli||0)+(cfg.desktop_budget?.enabled?' · giới hạn '+cfg.desktop_budget.deepseek_max_requests+' request DeepSeek, '+cfg.desktop_budget.deepseek_max_output_tokens+' output token/request.':'');}
async function saveSettings(){const cfg=structuredClone(state.config);Object.assign(cfg,{llm_provider:$('cfg-provider').value.trim(),output_language:$('cfg-language').value.trim(),quick_think_provider:$('cfg-quick-provider').value.trim()||null,deep_think_provider:$('cfg-deep-provider').value.trim()||null,quick_think_llm:$('cfg-quick-model').value.trim(),deep_think_llm:$('cfg-deep-model').value.trim(),max_debate_rounds:Number($('cfg-debate').value),max_risk_discuss_rounds:Number($('cfg-risk').value),checkpoint_enabled:$('cfg-checkpoint').checked,desktop_role_models:readRouting(),desktop_vietnam:{enabled:$('cfg-vietnam').checked,paper_enabled:$('cfg-paper').checked},desktop_usage:{enabled:$('cfg-usage').checked,cache_enabled:$('cfg-usage').checked},desktop_budget:{enabled:$('cfg-paid-budget').checked,deepseek_max_requests:Number($('cfg-paid-requests').value),deepseek_max_output_tokens:Number($('cfg-paid-output').value),deepseek_in_backtest:$('cfg-paid-backtest').checked}});document.querySelectorAll('[data-vendor]').forEach(x=>cfg.data_vendors[x.dataset.vendor]=x.value.trim());state.config=await api('save_config',{config:cfg});updateConfigUI();notice('Đã lưu cấu hình. Lượt chạy tiếp theo sẽ dùng các thiết lập này.','success');}
async function doctor(){const button=$('doctor-button');button.disabled=true;$('health-label').textContent='Đang kiểm tra…';try{const result=await api('doctor');$('doctor-output').textContent=JSON.stringify(result,null,2);$('health-label').textContent=result.status==='pass'?'Cài đặt hợp lệ':'Cần kiểm tra cấu hình';$('health-dot').className='status-dot '+(result.status==='pass'?'ok':'error');}catch(error){$('health-label').textContent='Kiểm tra cấu hình';$('health-dot').className='status-dot error';$('doctor-output').textContent=error.message;notice(error.message);}finally{button.disabled=false;}}
async function refreshHistory(){state.history=await api('history');$('report-count').textContent=state.history.length;renderHistory();const latest=state.history[0];$('latest-open').disabled=!latest;if(latest){$('latest-title').textContent=latest.ticker+' · '+latest.rating;$('latest-detail').textContent=latest.date+' · Báo cáo TradingAgents đã lưu';$('latest-open').onclick=guard(()=>openReport(latest.id,true));}return state.history;}
function renderHistory(){const list=$('report-list');list.replaceChildren();const query=$('report-search').value.toLowerCase();const items=state.history.filter(x=>(x.ticker+' '+x.date+' '+x.rating).toLowerCase().includes(query));for(const item of items){const button=node('button','report-item'+(state.reportId===item.id?' selected':''));const name=node('div');name.append(node('strong','',item.ticker),node('small','',item.date+' · '+new Date(item.modified*1000).toLocaleTimeString('vi-VN',{hour:'2-digit',minute:'2-digit'})+(item.backtest?' · Backtest':'')));button.append(name,node('span','rating',item.rating));button.onclick=guard(()=>openReport(item.id,true));list.append(button);}if(!items.length)list.append(node('div','empty-state','Chưa có báo cáo phù hợp.'));}
async function loadReport(id){const report=await api('report',{id});state.report=report;state.reportId=id;$('flow-caption').textContent='Đang xem lượt đã lưu · phân công tại thời điểm chạy, không phải cấu hình lượt tiếp theo';if(!(state.busy&&state.action==='analyze')){state.analysisReportId=id;state.savedNative=nativeReport(report);
 if(!workflowGroups().some(([, ,roles])=>roles.includes(state.selectedRole)))state.selectedRole='Portfolio Manager';
 state.executionModels=report.execution?.models||null;state.roleReports={};state.roleStates={};for(const section of report.sections){const role=state.savedNative?(section.name==='manager'?'TradingAgents Synthesis':section.name==='decision'?'Portfolio Manager':nativeGroups[0][2].includes(section.name)?section.name:null):sections[section.name];if(role){state.roleReports[role]={html:section.html,text:section.text,detail:'Báo cáo đã lưu · '+(state.history.find(x=>x.id===id)?.ticker||'Chưa rõ mã')+' · '+(state.history.find(x=>x.id===id)?.date||'')};state.roleStates[role]='completed';}}}return report;}

async function openReport(id,goToReports=false){await loadReport(id);renderEvidence();renderWorkflow();selectRole(state.selectedRole);$('current-full-report').disabled=!state.analysisReportId;$('open-report').disabled=false;$('copy-report').disabled=false;const select=$('report-section');select.replaceChildren(new Option('Báo cáo đầy đủ','all'));state.report.sections.forEach((section,index)=>select.add(new Option(sections[section.name]||section.name,String(index))));showReportSection();renderHistory();if(goToReports)navigate('reports');}
function showTransientPreview(preview){state.report=preview;state.reportId=null;const select=$('report-section');select.replaceChildren(new Option('Báo cáo đầy đủ — xem tạm','all'));preview.sections.forEach((section,index)=>select.add(new Option(sections[section.name]||section.name,String(index))));$('open-report').disabled=true;$('copy-report').disabled=true;showReportSection();navigate('reports');}
function showReportSection(){const choice=$('report-section').value;$('report-empty').hidden=true;$('report-frame').hidden=true;$('section-text').hidden=false;$('section-text').scrollTop=0;$('section-text').innerHTML=choice==='all'?state.report.rendered:state.report.sections[Number(choice)].html;if(choice==='all'||sections[state.report.sections[Number(choice)].name]==='Portfolio Manager'){const summary=executionSummary(state.report.integration);if(summary)$('section-text').prepend(summary);}}
async function refreshMemory(){const data=await api('memory');const entries=data.entries||[];const pending=entries.filter(x=>x.pending).length;const stats=$('memory-stats');stats.replaceChildren();for(const [number,label]of [[entries.length,'Quyết định đã lưu'],[pending,'Chờ settlement'],[entries.length-pending,'Đã có kết quả']]){const item=node('div','stat');item.append(node('strong','',number),node('span','',label));stats.append(item);}const body=$('memory-body');body.replaceChildren();for(const entry of entries.slice().reverse()){const row=node('tr');for(const value of [entry.ticker,entry.date,entry.rating,entry.pending?'Chờ kết quả':'Đã giải quyết',entry.reflection||entry.decision||entry.raw||'—']){const cell=node('td');if(String(value).length>360){const details=node('details');details.append(node('summary','','Đọc nhận định / bài học'),node('div','memory-text',value));cell.append(details);}else cell.textContent=String(value);row.append(cell);}body.append(row);}if(!entries.length){const row=node('tr');const td=node('td','','Chưa có quyết định trong memory. Chạy phân tích để bắt đầu ghi nhận.');td.colSpan=5;row.append(td);body.append(row);}}
function formatSummary(result){
 const parts=['Run ID: '+result.run_id,'Đã chạy: '+result.cells_run+' ô · Đã có từ trước: '+result.skipped];
 if(result.summary){
  const summary=result.summary;
  parts.push('Đã có kết quả giá: '+summary.resolved+' · Chờ đủ cửa sổ giá: '+summary.pending+' · Không chấm được (REVIEW): '+(summary.unscored??'chưa có bộ đếm'));
  const holding=(summary.holding||'cửa sổ cấu hình').replace(/(\d+) trading days/g,'$1 phiên giao dịch').replace('the configured window','cửa sổ cấu hình');
  parts.push('Cửa sổ đánh giá: '+holding+', tính từ giá đóng cửa đầu tiên sau ngày phân tích.');
  for(const [rating,score]of Object.entries(summary.by_rating||{})){
   const direction=rating==='Hold'?'Không dự báo chiều giá':Number.isFinite(score.hit_rate)?'Đúng chiều: '+(score.hit_rate*100).toFixed(1)+'%':'Chưa có tỷ lệ đúng chiều';
   const alpha=Number.isFinite(score.mean_alpha)?(score.mean_alpha>=0?'+':'')+(score.mean_alpha*100).toFixed(2)+'%':'chưa có dữ liệu';
   parts.push(rating+': n='+(score.count??'chưa rõ')+' · '+direction+' · Alpha bình quân: '+alpha);
  }
  parts.push('Alpha là lợi suất cổ phiếu trừ lợi suất benchmark. Các ô được đánh giá độc lập, không mô phỏng vị thế nối tiếp; đây không phải lãi/lỗ của tài khoản tiền ảo.');
  parts.push('Hold không có chiều dự báo để chấm đúng/sai. Ô đang chờ và REVIEW không được tính vào tỷ lệ đúng chiều.');
  parts.push('Mỗi ô dùng một lượt lấy mẫu model. Nguồn văn bản lịch sử có thể thiếu phiên bản đúng thời điểm; kết quả không chứng minh khả năng dự báo lặp lại.');
 }
 if(result.failures?.length)parts.push('Các ô thất bại:\n'+result.failures.map(x=>x.join(' · ')).join('\n'));
 if(result.settlement_failures?.length)parts.push('Chưa settlement:\n'+result.settlement_failures.map(x=>x.join(' · ')).join('\n'));
 return parts.join('\n\n');
}
async function refreshSubscription(){const result=await api('subscription_status');$('subscription-status').textContent=result.signed_in?'Đã đăng nhập'+(result.email?' · '+result.email:''):'Chưa đăng nhập';$('subscription-status').className='badge'+(result.signed_in?' running':'');return result;}
async function useSubscription(){
 const auth=await refreshSubscription();
 if(!auth.signed_in){notice('Đăng nhập ChatGPT trước khi sử dụng Subscription.');return;}
 const catalog=await api('subscription_models');
 const first=catalog.models?.[0]?.id;
 if(!first)throw new Error('Chưa lấy được model của gói ChatGPT.');
 const cfg={...state.config,llm_provider:'chatgpt',quick_think_provider:null,deep_think_provider:null,
  backend_url:null,quick_think_backend_url:null,deep_think_backend_url:null,
  quick_think_llm:first,deep_think_llm:first,desktop_role_models:{},temperature:null,max_tokens:null};
 state.config=await api('save_config',{config:cfg});
 updateConfigUI();renderWorkflow();
 notice('Đã chọn ChatGPT Subscription cho toàn bộ đội ngũ. Có thể đổi model từng tầng trong cấu hình.','success');
}
function defaultModel(provider,tier='quick'){if(provider==='agy_cli')return 'gemini-4-neon-high';if(provider==='codex_cli')return tier==='deep'?'gpt-6.1-sol':'gpt-6-luna';if(provider==='deepseek')return 'deepseek-flash';return state.modelCatalog[provider]?.[tier]?.find(x=>x[1]!=='custom')?.[1]||'';}
function renderRouting(){const routes=state.routingDraft===null?(state.config.desktop_role_models||{}):state.routingDraft;const body=$('routing-body');body.replaceChildren();for(const [,team,roles]of groups){for(const role of roles){const spec=routes[role];const row=node('tr');const label=node('td');label.append(node('strong','',role),node('small','',team));const providerCell=node('td');const select=node('select');select.dataset.roleProvider=role;select.setAttribute('aria-label','Nhà cung cấp cho '+role);select.add(new Option('Thừa kế theo tầng',''));for(const [value,name]of Object.entries(providerNames))select.add(new Option(name,value));select.value=spec?.provider||'';const modelCell=node('td');const input=node('input');input.dataset.roleModel=role;input.setAttribute('aria-label','Model cho '+role);input.value=spec?.model||'';input.placeholder='Dùng model mặc định theo tầng';input.disabled=!select.value;select.onchange=()=>{input.disabled=!select.value;input.value=select.value?defaultModel(select.value):'';effort.value=select.value==='agy_cli'?'high':'';};providerCell.append(select);modelCell.append(input);const effortCell=node('td');const effort=node('select');effort.dataset.roleEffort=role;effort.setAttribute('aria-label','Reasoning effort cho '+role);for(const v of ['','low','medium','high','xhigh','max'])effort.add(new Option(v||'Mặc định',v));effort.value=spec?.effort||'';effortCell.append(effort);row.append(label,providerCell,modelCell,effortCell);body.append(row);}}}
function readRouting(){const routes={};for(const field of document.querySelectorAll('[data-role-provider]')){if(!field.value)continue;const model=[...document.querySelectorAll('[data-role-model]')].find(x=>x.dataset.roleModel===field.dataset.roleProvider)?.value.trim();if(!model)throw new Error('Chọn model cho '+field.dataset.roleProvider);const previous=(state.routingDraft||state.config.desktop_role_models)?.[field.dataset.roleProvider];const effort=[...document.querySelectorAll('[data-role-effort]')].find(x=>x.dataset.roleEffort===field.dataset.roleProvider)?.value;routes[field.dataset.roleProvider]={provider:field.value,model,...(['codex_cli','deepseek','agy_cli'].includes(field.value)&&effort?{effort}:{}),...(previous?.max_tokens&&previous.provider===field.value?{max_tokens:previous.max_tokens}:{}),...(previous?.backend_url&&previous.provider===field.value?{backend_url:previous.backend_url}:{})};}return routes;}
const dataKeySources=[
 {provider:'fred',name:'FRED',description:'Vĩ mô quốc tế cho phân tích Việt Nam: có thể dùng nguồn công khai không cần khóa. Backtest cần bản lưu đúng ngày hoặc API key để truy vấn lịch sử.',url:'https://fred.stlouisfed.org/docs/api/api_key.html'},
 {provider:'alpha_vantage',name:'Alpha Vantage',description:'Nguồn tùy chọn của repo. Phạm vi mã chứng khoán và hạn mức phụ thuộc nhà cung cấp; không bảo đảm hỗ trợ mã .VN.',url:'https://www.alphavantage.co/support/#api-key'}
];
function mountDataSourceKeys(){
 if($('data-source-keys'))return;
 const section=node('section','panel padded');section.id='data-source-keys';
 section.append(node('h2','','Khóa nguồn dữ liệu'),node('p','help','Bổ sung quyền truy cập cho các công cụ có sẵn. Lưu khóa không tự đổi vendor; khóa được giữ riêng trên máy và không xuất vào báo cáo.'));
 const grid=node('div','data-key-grid');
 for(const source of dataKeySources){
  const card=node('article','data-key-card');card.append(node('h3','',source.name),node('p','help',source.description));
  const status=node('span','provider-state','Chưa kiểm tra');status.id='data-'+source.provider+'-status';status.setAttribute('role','status');
  const label=node('label','secret-label',source.provider==='fred'?'API key (tùy chọn)':'API key');const input=node('input');input.id='data-'+source.provider+'-key';input.type='password';input.autocomplete='off';input.spellcheck=false;input.placeholder='Nhập khóa '+source.name;label.append(input);
  const actions=node('div','key-actions');const save=node('button','button primary','Lưu khóa');const remove=node('button','text-button','Xóa khóa');
  const refresh=async()=>{const result=await api('api_key_status',{provider:source.provider});status.textContent=dataKeyStatus(source.provider,result.configured);status.className='provider-state '+(result.configured?'connected':'');};
  const change=operation=>guard(async()=>{save.disabled=remove.disabled=true;try{await operation();input.value='';await refresh();}finally{save.disabled=remove.disabled=false;}});
  save.onclick=change(async()=>{await api('save_api_key',{provider:source.provider,key:input.value});notice('Đã lưu khóa '+source.name+' trên máy.','success');});
  remove.onclick=change(async()=>{await api('remove_api_key',{provider:source.provider});notice('Đã xóa khóa '+source.name+' trong file cấu hình cục bộ.','success');});
  const link=node('a','help','Lấy khóa tại '+source.name+' ↗');link.href=source.url;link.target='_blank';link.rel='noopener noreferrer';
  actions.append(save,remove);card.append(status,label,actions,link);grid.append(card);
 }
 section.append(grid);$('routing-panel').before(section);
}
async function refreshDataSourceKeys(){
 mountDataSourceKeys();
 await Promise.all(dataKeySources.map(async source=>{const status=$('data-'+source.provider+'-status');try{const result=await api('api_key_status',{provider:source.provider});status.textContent=dataKeyStatus(source.provider,result.configured);status.className='provider-state '+(result.configured?'connected':'');}catch(error){status.textContent='Chưa xác minh khóa';status.className='provider-state warning-text';}}));
}
async function refreshDeepSeek(){const result=await api('api_key_status',{provider:'deepseek'});state.deepseekConfigured=result.configured;$('deepseek-key-status').textContent=result.configured?'Đã lưu khóa trên máy':'Chưa cấu hình khóa';$('deepseek-key-status').className='provider-state '+(result.configured?'connected':'');await refreshDataSourceKeys();return result;}
async function useDefaultProvider(provider){if(provider==='deepseek'&&!state.deepseekConfigured)throw new Error('Lưu khóa DeepSeek trước khi sử dụng.');if(provider==='deepseek'&&state.config.desktop_budget?.enabled){const preset=state.routingPresets.balanced_two;if(!preset)throw new Error('Chờ đồng bộ cấu hình mới.');const cfg={...state.config,desktop_role_models:structuredClone(preset.routes),desktop_budget:structuredClone(preset.budget)};state.config=await api('save_config',{config:cfg});updateConfigUI();renderWorkflow();notice('Đã áp dụng Codex 7 · DeepSeek 6.','success');return;}const cfg={...state.config,llm_provider:provider,quick_think_provider:null,deep_think_provider:null,backend_url:null,quick_think_backend_url:null,deep_think_backend_url:null,quick_think_llm:defaultModel(provider),deep_think_llm:defaultModel(provider,'deep'),desktop_role_models:{}};state.config=await api('save_config',{config:cfg});updateConfigUI();notice('Đã chọn '+providerNames[provider]+'.','success');}
function codexRoleSpec(role){const light=['Market Analyst','News Analyst','Fundamentals Analyst','Memory Log'].includes(role);return {provider:'codex_cli',model:light?'gpt-6-luna':'gpt-6.1-sol',effort:role==='Portfolio Manager'?'high':light||['Research Manager','Trader','Conservative Analyst'].includes(role)?'medium':'low'};}
function readPaidBudget(){return {enabled:$('cfg-paid-budget').checked,deepseek_max_requests:Number($('cfg-paid-requests').value),deepseek_max_output_tokens:Number($('cfg-paid-output').value),deepseek_in_backtest:$('cfg-paid-backtest').checked};}
function presetRouting(trio=false){if(!state.deepseekConfigured){notice('Thêm khóa DeepSeek trước khi dùng mẫu phối hợp.');return;}const preset=state.routingPresets[trio?'balanced_three':'balanced_two'];if(!preset)throw new Error('Chờ đồng bộ cấu hình mới để chọn mẫu.');state.routingDraft=structuredClone(preset.routes);const budget=preset.budget;$('cfg-paid-budget').checked=budget.enabled;$('cfg-paid-requests').value=budget.deepseek_max_requests;$('cfg-paid-output').value=budget.deepseek_max_output_tokens;$('cfg-paid-backtest').checked=budget.deepseek_in_backtest;renderRouting();$('routing-budget-summary').textContent=(trio?'Codex 5 · DeepSeek 5 · Neon 3':'Codex 7 · DeepSeek 6')+' · tối đa '+budget.deepseek_max_requests+' request DeepSeek/lượt, '+budget.deepseek_max_output_tokens+' output token/request. Chưa lưu.';notice('Đã điền mẫu phân công cân bằng. Bấm Lưu phân công để áp dụng cả phân công và giới hạn mới.','success');}
$('save-deepseek-key').onclick=guard(async()=>{const key=$('deepseek-key').value;await api('save_api_key',{provider:'deepseek',key});$('deepseek-key').value='';await refreshDeepSeek();notice('Đã lưu khóa DeepSeek riêng trên máy.','success');});
$('remove-deepseek-key').onclick=guard(async()=>{await api('remove_api_key',{provider:'deepseek'});await refreshDeepSeek();notice('Đã xóa khóa DeepSeek trong file cấu hình cục bộ.','success');});
$('test-deepseek').onclick=guard(async()=>{if(!state.deepseekConfigured)throw new Error('Chưa có khóa DeepSeek.');await launch('test_provider',{provider:'deepseek',model:defaultModel('deepseek')});notice('Đang gửi một yêu cầu kiểm tra kết nối DeepSeek.','success');});
$('use-codex').onclick=guard(()=>useDefaultProvider('codex_cli'));$('use-deepseek').onclick=guard(()=>useDefaultProvider('deepseek'));
$('save-routing').onclick=guard(async()=>{state.config=await api('save_config',{config:{...state.config,desktop_role_models:readRouting(),desktop_budget:readPaidBudget()}});updateConfigUI();renderWorkflow();notice('Đã lưu phân công mô hình cho đội ngũ TradingAgents.','success');});
$('preset-cli').onclick=()=>{const routes={};for(const [,,roles]of groups)for(const role of roles)routes[role]=codexRoleSpec(role);state.routingDraft=routes;renderRouting();notice('Mẫu dùng Codex CLI cho toàn bộ vai trò. Bấm Lưu phân công để áp dụng.','success');};
if($('preset-trio'))$('preset-trio').onclick=()=>presetRouting(true);$('preset-codex-deepseek').onclick=()=>presetRouting();$('preset-inherit').onclick=()=>{state.routingDraft={};renderRouting();notice('Đã chọn thừa kế hai tầng. Bấm Lưu phân công để áp dụng.','success');};
for(const button of document.querySelectorAll('[data-settings-anchor]'))button.onclick=()=>{const main=document.querySelector('main');main.scrollTop=$(button.dataset.settingsAnchor).offsetTop-main.offsetTop-18;};
window.tradingAgents.onEvent(event=>{const data=event.payload||{};switch(event.type){
 case 'node':if(data.name){state.roleStates[data.name]=data.status;renderWorkflow();if(data.status==='running')$('flow-caption').textContent='Đang xử lý: '+data.name;}break;
 case 'role_report':state.roleReports[data.name]={html:data.html,text:data.text,detail:'Kết quả vừa hoàn tất · '+(state.runTicker||$('ticker').value)+' · '+(state.runDate||$('trade-date').value)};state.roleStates[data.name]='completed';renderWorkflow();eventLog('progress',data.name+' đã cập nhật báo cáo');if(state.selectedRole===data.name||!state.roleReports[state.selectedRole])selectRole(data.name);break;
 case 'tool':if(data.status==='running'){state.tools++;if($('metric-tools'))$('metric-tools').textContent='Lượt công cụ: '+state.tools;eventLog('tool',data.name);}break;
 case 'inference':state.llms++;if($('metric-llm'))$('metric-llm').textContent='Lượt LLM: '+state.llms;eventLog('model','Đang suy luận · lượt '+state.llms);break;
 case 'warning':eventLog('warning',data.message);break;
 case 'started':state.runTicker=data.ticker;state.runDate=data.date;eventLog('progress',data.ticker+' · '+data.date);break;
 case 'cell':$('backtest-output').className='backtest-summary';$('backtest-output').textContent='Đang xử lý ô '+data.done+'/'+data.total+'\n'+data.ticker+' · '+data.date;break;
 case 'subscription_pending':state.authAttempt=data.attempt_id;$('subscription-flow').hidden=false;break;
 case 'subscription_url':state.authAttempt=data.attempt_id;$('subscription-url').href=data.url;$('subscription-url').textContent='Mở trang đăng nhập ChatGPT ↗';$('subscription-flow').hidden=false;break;
 case 'subscription_message':eventLog('progress',data.message);break;
 case 'subscription_status':refreshSubscription().catch(()=>{});break;
 case 'completed':{const action=state.action;setBusy(false);$('flow-caption').textContent='Đã hoàn tất tác vụ.';$('run-badge').textContent='Hoàn tất';eventLog('progress','Tác vụ hoàn tất.');if(action==='analyze'){if(data.report_id){refreshHistory().then(()=>openReport(data.report_id,false)).then(()=>selectRole('Portfolio Manager')).then(()=>data.show?navigate('reports'):null).catch(e=>notice(e.message));}else{state.report={integration:data};renderEvidence();selectRole('Portfolio Manager');if(data.show&&data.preview)showTransientPreview(data.preview);notice('Phân tích hoàn tất. Báo cáo role đang có trong phiên này; tùy chọn lưu báo cáo đã tắt.','success');}}else if(action==='backtest'){$('backtest-output').className='backtest-summary';$('backtest-output').textContent=formatSummary(data);$('bt-run-id').value=data.run_id||'';refreshHistory().catch(()=>{});}else if(action==='test_provider'){notice('Đã kết nối '+(providerNames[data.provider]||data.provider)+'.','success');}else if(action==='paper_advance'){refreshPaper().catch(e=>notice(e.message));notice('Đã đối soát tài khoản tiền ảo theo các phiên đã đóng.','success');}else if(action==='settle'){refreshMemory().catch(()=>{});notice('Đã xử lý settlement. '+JSON.stringify(data),'success');}else if(action==='subscription_login'){$('subscription-flow').hidden=true;refreshSubscription().catch(()=>{});notice('Đăng nhập ChatGPT thành công. Bấm “Sử dụng Subscription” để chọn provider.','success');}break;}
 case 'grounding':eventLog('progress','Đã kiểm tra context '+data.role+' · '+data.news_count+' tiêu đề có ID nguồn.');break;
 case 'quantitative':eventLog('progress',data.ticker+' · '+data.available+'/'+(data.applicable_total??data.total)+' chỉ tiêu có số liệu'+(data.not_applicable?' · '+data.not_applicable+' không áp dụng':'')+' · giá phiên '+data.quote_date);break;
 case 'usage':break;
 case 'progress':eventLog('progress',data.message);break;
 case 'failed':for(const role in state.roleStates)if(state.roleStates[role]==='running')state.roleStates[role]='failed';renderWorkflow();if(state.action==='subscription_login'){$('subscription-flow').hidden=true;state.authAttempt=null;}setBusy(false);$('run-badge').textContent='Cần kiểm tra';$('run-badge').className='badge failed';eventLog('error',data.message);notice(data.message);break;
 case 'cancelled':for(const role in state.roleStates)if(state.roleStates[role]==='running')state.roleStates[role]='cancelled';renderWorkflow();if(state.action==='subscription_login'){$('subscription-flow').hidden=true;state.authAttempt=null;$('subscription-url').href='#';}setBusy(false);$('run-badge').textContent='Đã dừng';eventLog('progress',data.message);notice(data.message,'success');break;
}});
for(const button of document.querySelectorAll('[data-page]'))button.onclick=()=>navigate(button.dataset.page);
$('analysis-form').onsubmit=guard(startAnalysis);$('doctor-button').onclick=guard(doctor);$('cancel-button').onclick=guard(()=>api('cancel'));$('bt-cancel').onclick=guard(()=>api('cancel'));
$('clear-events').onclick=()=>{state.events=0;$('event-log').replaceChildren(node('div','empty-state','Tiến trình tiếp theo sẽ xuất hiện ở đây.'));};
$('asset-type').onchange=()=>{const field=document.querySelector('#analysis-form .analyst-options input[value=fundamentals]');field.disabled=$('asset-type').value==='crypto';field.checked=!field.disabled;};
$('save-settings').onclick=guard(saveSettings);$('save-json').onclick=guard(async()=>{state.config=await api('save_config',{config:JSON.parse($('config-json').value)});updateConfigUI();notice('Đã lưu toàn bộ cấu hình.','success');});
$('report-search').oninput=renderHistory;$('refresh-reports').onclick=guard(refreshHistory);$('report-section').onchange=showReportSection;$('open-report').onclick=guard(()=>api('open_report',{id:state.reportId}));$('copy-report').onclick=guard(async()=>{await api('copy_report',{id:state.reportId});notice('Đã sao chép báo cáo Markdown.','success');});$('current-full-report').onclick=guard(()=>openReport(state.analysisReportId,true));
$('backtest-form').onsubmit=guard(async event=>{event.preventDefault();const chosen=[...document.querySelectorAll('.bt-analysts input:checked')].filter(x=>!x.disabled).map(x=>x.value);if(!chosen.length)throw new Error('Chọn ít nhất một analyst cho backtest.');const book=$('bt-portfolio').value.trim();await launch('backtest',{asset_type:$('bt-asset').value,analysts:chosen,portfolio:book?JSON.parse(book):null,tickers:$('bt-tickers').value,start:$('bt-start').value,end:$('bt-end').value,every:Number($('bt-every').value),run_id:$('bt-run-id').value.trim()});});
$('bt-asset').onchange=()=>{const field=document.querySelector('.bt-analysts input[value=fundamentals]');field.disabled=$('bt-asset').value==='crypto';field.checked=!field.disabled;};
$('save-report-flag').onchange=()=>{const enabled=$('save-report-flag').checked;$('html-report-flag').disabled=!enabled;};
$('settle-all-button').onclick=guard(()=>launch('settle',{all:true}));
$('clear-checkpoints').onclick=guard(async()=>{const result=await api('clear_checkpoints');if(!result.cancelled)notice('Đã xóa '+result.cleared+' checkpoint. Lượt tiếp theo bắt đầu mới.','success');});
$('refresh-memory').onclick=guard(refreshMemory);$('settle-button').onclick=guard(()=>launch('settle',{ticker:$('settle-ticker').value}));$('open-env').onclick=guard(()=>api('open_env'));
$('subscription-login').onclick=guard(()=>launch('subscription_login',{}));$('subscription-use').onclick=guard(useSubscription);$('subscription-logout').onclick=guard(async()=>{const result=await api('subscription_logout');await refreshSubscription();notice(result.result==='forgotten'?'Đã xóa đăng nhập trên máy; chưa xác nhận thu hồi tại OpenAI.':'Đã đăng xuất ChatGPT.','success');});$('subscription-submit').onclick=guard(async()=>{await api('subscription_redirect',{attempt_id:state.authAttempt,url:$('subscription-redirect').value});$('subscription-redirect').value='';notice('Đã chuyển địa chỉ cho bước xác thực.','success');});
const authCancel=node('button','button subtle','Dừng đăng nhập');authCancel.id='subscription-cancel';authCancel.hidden=true;authCancel.onclick=guard(()=>api('cancel'));document.querySelector('.auth-actions').append(authCancel);
document.addEventListener('click',guard(async event=>{const link=event.target.closest('a[href]');if(!link)return;event.preventDefault();const href=link.getAttribute('href');if(/^https?:\/\//.test(href))await api('open_source',{url:href});}));
window.tradingAgents.onMenu(guard(async command=>{if(command.action==='navigate')navigate(command.payload.page);else if(command.action==='analyze'){navigate('analysis');if(!state.busy)await startAnalysis();}else if(command.action==='cancel')await api('cancel');else if(command.action==='doctor')await doctor();else if(command.action==='open_report'&&state.reportId)await api('open_report',{id:state.reportId});else if(command.action==='copy_report'&&state.reportId)await api('copy_report',{id:state.reportId});}));
document.addEventListener('keydown',event=>{if(event.metaKey&&event.key==='1'){event.preventDefault();navigate('analysis');}if(event.metaKey&&event.key==='Enter'&&state.page==='analysis'&&!state.busy){event.preventDefault();guard(startAnalysis)();}});
setInterval(()=>{if(state.busy&&state.started){const seconds=Math.floor((Date.now()-state.started)/1000);$('elapsed').textContent=Math.floor(seconds/60)+'m '+String(seconds%60).padStart(2,'0')+'s';}},1000);
function applyMetadata(meta){state.nativeModels=meta.native_models||{};state.config=meta.config;state.modelCatalog=meta.models||{};state.routingPresets=meta.routing_presets||{};state.history=meta.history||[];$('version').textContent='TradingAgents v'+meta.version;$('trade-date').value=meta.today;$('trade-date').max=meta.today;$('bt-end').value=meta.today;$('bt-end').max=meta.today;$('bt-start').max=meta.today;$('providers').replaceChildren();for(const provider of meta.providers)$('providers').append(new Option(provider,provider));updateConfigUI();renderWorkflow();renderHistory();}
async function init(){renderWorkflow();const cached=await api('bootstrap').catch(()=>null);if(cached){applyMetadata(cached);$('top-status').textContent='Đang đồng bộ bộ dữ liệu · đang xem cấu hình lần mở trước';$('health-label').textContent='Đang khởi động';}const meta=await api('meta');applyMetadata(meta);await refreshHistory();if(state.history[0]&&!syncEngine())await openReport(state.history[0].id,false);const active=await api('status');if(active){state.started=active.started;setBusy(true,active.action);}else setBusy(false);$('health-label').textContent='Đã nạp cấu hình';$('health-dot').className='status-dot ready';}
init().catch(error=>notice('Không kết nối được TradingAgents: '+error.message));

const metricLabels={"revenue_ttm":"Doanh thu TTM","net_profit_ttm":"Lợi nhuận sau thuế TTM","net_profit_parent_ttm":"Lợi nhuận công ty mẹ TTM","operating_cashflow_ttm":"Dòng tiền hoạt động TTM","capex_signed_ttm":"Tiền chi đầu tư tài sản TTM (có dấu)","fcf_ttm":"Dòng tiền tự do TTM (theo định nghĩa ghi chú)","net_margin_ttm":"Biên lợi nhuận ròng TTM","cash_conversion_ttm":"Dòng tiền hoạt động / lợi nhuận TTM","cash_and_equivalents":"Tiền và tương đương tiền","cash_less_borrowings":"Tiền và tương đương tiền trừ nợ vay","eps_basic_reported_period":"EPS cơ bản của kỳ báo cáo","pe_ttm":"P/E theo vốn hóa / LN công ty mẹ TTM","pb":"P/B theo vốn chủ thuộc công ty mẹ","roe_ttm":"ROE công ty mẹ TTM","close": "Giá đóng cửa", "volume": "Khối lượng phiên", "adv20": "Khối lượng bình quân 20 phiên", "turnover20": "Giá trị giao dịch xấp xỉ, 20 phiên", "return_20d": "Lợi suất 20 phiên", "return_60d": "Lợi suất 60 phiên", "return_252d": "Lợi suất 252 phiên", "volatility20_annual": "Biến động năm hóa, cửa sổ 20 phiên", "max_drawdown252": "Sụt giảm tối đa, tối đa 252 phiên", "historical_var95_1d": "VaR lịch sử 95%, một phiên", "historical_cvar95_1d": "CVaR lịch sử 95%, một phiên", "close_10_ema": "EMA 10", "close_50_sma": "SMA 50", "close_200_sma": "SMA 200", "rsi": "RSI", "atr": "ATR", "boll": "Bollinger — đường giữa", "boll_ub": "Bollinger — dải trên", "boll_lb": "Bollinger — dải dưới", "macd": "MACD", "macds": "MACD — tín hiệu", "macdh": "MACD — histogram", "beta60_vnindex": "Beta so với VNINDEX", "revenue": "Doanh thu thuần", "gross_profit": "Lợi nhuận gộp", "operating_profit": "Lợi nhuận hoạt động", "net_profit_parent": "Lợi nhuận thuộc công ty mẹ", "total_assets": "Tổng tài sản", "equity": "Vốn chủ sở hữu", "current_assets": "Tài sản ngắn hạn", "current_liabilities": "Nợ ngắn hạn", "short_term_borrowings": "Vay ngắn hạn", "long_term_borrowings": "Vay dài hạn", "operating_cashflow": "Dòng tiền hoạt động", "capex_cash_outflow": "Tiền chi đầu tư tài sản", "current_ratio": "Hệ số thanh toán hiện hành", "borrowings_to_equity": "Nợ vay / vốn chủ sở hữu", "gross_margin": "Biên lợi nhuận gộp", "revenue_yoy": "Tăng trưởng doanh thu cùng kỳ"};
Object.assign(metricLabels,{"equity_parent_end_ttm": "Vốn chủ công ty mẹ cuối kỳ TTM", "equity_parent_begin_ttm": "Vốn chủ công ty mẹ đầu kỳ TTM", "shares_marketcap_observed": "Số cổ phiếu dùng trong vốn hóa nguồn", "market_cap_at_canonical_close": "Vốn hóa đối chiếu giá đóng cửa", "provider_pe_ttm_observed": "P/E nhà cung cấp (đối chiếu)", "provider_pb_observed": "P/B nhà cung cấp (đối chiếu)", "provider_roe_ttm_observed": "ROE nhà cung cấp (đối chiếu)", "vn_cpi": "CPI Việt Nam — chỉ số NSDP", "vn_cpi_yoy": "CPI Việt Nam cùng kỳ", "vn_cpi_mom": "CPI Việt Nam so tháng trước — chuỗi NSDP", "vn_labor_force": "Lực lượng lao động Việt Nam (15+)", "vn_employment": "Người có việc làm Việt Nam (15+)", "vn_unemployment": "Thất nghiệp trong độ tuổi — NSDP", "vn_youth_unemployment": "Thất nghiệp thanh niên 15–24 — NSDP", "vn_underemployment": "Thiếu việc làm trong độ tuổi — NSDP", "vn_release_cpi_yoy": "CPI tháng cùng kỳ — thông cáo NSO", "vn_release_cpi_mom": "CPI so tháng trước — thông cáo NSO", "vn_release_unemployment": "Thất nghiệp trong độ tuổi — thông cáo NSO", "vn_release_youth_unemployment": "Thất nghiệp thanh niên — thông cáo NSO", "vn_release_underemployment": "Thiếu việc làm trong độ tuổi — thông cáo NSO"});
Object.assign(metricLabels,{"vn_release_labor_force":"Lực lượng lao động 15+ — ước tính NSO", "vn_release_employment":"Người có việc làm — ước tính NSO", "vn_release_gdp_yoy":"Tăng trưởng GDP quý — thông cáo NSO","vn_nominal_gdp": "GDP danh nghĩa theo quý", "vn_real_gdp": "GDP thực theo quý", "vn_real_gdp_yoy": "Tăng trưởng GDP thực cùng quý năm trước", "vn_iip": "Chỉ số sản xuất công nghiệp — gốc 2015", "vn_iip_yoy": "IIP so cùng tháng năm trước", "vn_iip_mom": "IIP so tháng trước (không điều chỉnh mùa vụ)", "vn_fx_usd_cash_buy": "USD/VND Vietcombank — mua tiền mặt", "vn_fx_usd_transfer_buy": "USD/VND Vietcombank — mua chuyển khoản", "vn_fx_usd_sell": "USD/VND Vietcombank — bán"});
Object.assign(metricLabels,{"vn_holder_records_announced_365d": "Dòng công bố giao dịch cổ đông trong 365 ngày", "vn_holder_dated_buy_shares_365d": "Mua đã báo kết quả có ngày — 365 ngày", "vn_holder_dated_sell_shares_365d": "Bán đã báo kết quả có ngày — 365 ngày", "vn_holder_dated_esop_buy_shares_365d": "Trong đó mua ESOP có ngày — 365 ngày", "vn_holder_unknown_mechanism_results_365d": "Kết quả chưa rõ phương thức — 365 ngày", "vn_insider_dated_buy_shares_365d": "Mua của người nội bộ đã phân loại — 365 ngày", "vn_insider_dated_sell_shares_365d": "Bán của người nội bộ đã phân loại — 365 ngày", "vn_holder_planned_buy_shares_active": "Khối lượng đăng ký mua còn trong kỳ (chưa thực hiện)"});
Object.assign(metricLabels,{"bank_customer_loans_gross": "Dư nợ cho vay khách hàng trước dự phòng", "bank_customer_loans_net": "Cho vay khách hàng sau dự phòng", "bank_customer_loan_allowance_signed": "Dự phòng cho vay khách hàng (có dấu)", "bank_customer_deposits": "Tiền gửi khách hàng", "bank_interbank_placements_loans": "Tiền gửi và cho vay tổ chức tín dụng khác", "bank_sbv_balances": "Tiền gửi tại NHNN", "bank_valuable_papers_issued": "Trái phiếu/CD/giấy tờ có giá đã phát hành", "bank_accounting_loan_deposit_ratio": "Dư nợ/tiền gửi kế toán — không phải LDR NHNN", "bank_loan_allowance_ratio": "Dự phòng cho vay / dư nợ (đã đối chiếu)", "bank_net_interest_income_ttm": "Thu nhập lãi thuần TTM", "bank_interest_income_ttm": "Thu nhập lãi TTM", "bank_interest_expense_signed_ttm": "Chi phí lãi TTM (có dấu)", "bank_net_fee_income_ttm": "Thu nhập dịch vụ thuần TTM", "bank_operating_income_ttm": "Tổng thu nhập hoạt động TTM", "bank_operating_expense_signed_ttm": "Chi phí hoạt động TTM (có dấu)", "bank_preprovision_profit_ttm": "Lợi nhuận trước dự phòng TTM", "bank_credit_provision_signed_ttm": "Chi phí dự phòng tín dụng TTM (có dấu)", "bank_cost_income_ratio_ttm": "CIR kế toán TTM — tự tính", "bank_noninterest_income_ttm": "Thu nhập ngoài lãi TTM — tự tính", "bank_provider_nim_observed": "NIM nguồn — chưa đối soát phương pháp", "bank_provider_casa_observed": "CASA nguồn — chưa đối soát mẫu số", "bank_provider_npl_observed": "Tỷ lệ nợ xấu nguồn — chưa đối soát nhóm nợ", "bank_provider_ldr_observed": "LDR nguồn — chưa xác minh định nghĩa", "bank_provider_cost_income_signed_observed": "CIR nguồn (có dấu) — cửa sổ chưa xác minh", "bank_provider_npl_coverage_signed_observed": "Bao phủ nợ xấu nguồn (có dấu)", "bank_provider_loan_allowance_ratio_observed": "Dự phòng/dư nợ nguồn — để đối chiếu"});
Object.assign(metricLabels,{"vn_credit_stock":"Dư nợ tín dụng toàn hệ thống — NHNN/DIV","vn_credit_ytd":"Tín dụng so với cuối năm trước — NHNN/DIV","vn_credit_yoy":"Tín dụng so cùng kỳ — NHNN/DIV","vn_new_deposit_rate":"Lãi suất tiền gửi giao dịch mới — không phải lãi suất điều hành"});
Object.assign(metricLabels,{"registered_shares":"Cổ phiếu đăng ký VSDC — không tự suy ra số lưu hành"});
Object.assign(metricLabels,{
 vn_release_iip_mom:'IIP cả nước so tháng trước · Cục Thống kê',
 vn_release_iip_yoy:'IIP cả nước so cùng kỳ · Cục Thống kê',
 vn_release_iip_manufacturing_yoy:'IIP chế biến, chế tạo so cùng kỳ',
 vn_release_iip_mining_yoy:'IIP khai khoáng so cùng kỳ',
 vn_release_iip_power_yoy:'IIP sản xuất và phân phối điện so cùng kỳ',
 vn_release_iip_water_yoy:'IIP cấp nước và xử lý chất thải so cùng kỳ',
});
function metricValue(m){if(m.status==='not_applicable')return 'Không áp dụng cho ngân hàng';if(m.value===null)return 'Không có dữ liệu';if(m.unit.startsWith('fraction'))return formatNumber(m.value*100)+' %'+(m.unit.endsWith('/year')?'/năm':m.unit.endsWith('/day')?'/phiên':'');const units={'VND/share':'VND/cp','shares':'cp','shares/day':'cp/phiên','VND/day':'VND/phiên','ratio':'lần','index':'điểm','persons':'người','records':'dòng','percent':'%','VND at 2010 prices':'VND (giá năm 2010)','VND at 2020 prices':'VND (giá năm 2020)'};return formatNumber(m.value)+' '+(units[m.unit]||m.unit);}
function formatNumber(value){return value===null||value===undefined?'Không có dữ liệu':new Intl.NumberFormat('vi-VN',{maximumFractionDigits:5}).format(value);}
function stat(container,label,value){const box=node('div','stat');box.append(node('span','',label),node('strong','',value));container.append(box);}
function renderEvidence(){const data=state.report?.integration||{};const q=data.quantitative;$('usage-details').replaceChildren();$('usage-summary').textContent='Báo cáo này chưa lưu bộ đếm usage.';const summary=$('evidence-summary');summary.replaceChildren();const body=$('evidence-body');body.replaceChildren();$('evidence-notes').replaceChildren();$('decision-card').replaceChildren(node('h2','','Quyết định danh mục'));if(!q){$('evidence-date').textContent='Báo cáo chưa có dữ liệu kiểm chứng';$('decision-card').append(node('p','help','Chọn hoặc chạy báo cáo mới có tích hợp dữ liệu Việt Nam.'));return;}stat(summary,'Mã / tiền tệ',q.ticker+' · VND');stat(summary,'Chỉ tiêu có số liệu',Object.values(q.metrics).filter(m=>m.value!==null).length+' / '+Object.values(q.metrics).filter(m=>m.status!=='not_applicable').length+' · '+Object.values(q.metrics).filter(m=>m.status==='not_applicable').length+' không áp dụng');stat(summary,'Giá phiên đã đóng',q.quote_date);$('evidence-date').textContent=q.quote_date;for(const [key,m]of Object.entries(q.metrics)){const tr=node('tr');tr.append(node('td','',metricLabels[key]||key),node('td',m.value===null||m.status==='stale'?'mono warning-text':'mono',metricValue(m)+(m.status==='stale'?' · Nguồn chậm':'')),node('td','',m.asof.replace(' public:',' · công bố ')+(m.published?' · công bố '+new Date(m.published).toLocaleDateString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh'}):'')),node('td','',m.formula+' · '+m.source));body.append(tr);}const account=data.account_metrics;if(account?.status==='available'){for(const [key,m]of Object.entries(account.metrics)){const tr=node('tr');const labels={current_ticker_exposure:'Giá trị vị thế hiện tại',current_ticker_weight:'Tỷ trọng mã hiện tại',current_ticker_historical_var95_vnd:'VaR vị thế quy VND (lịch sử)',current_ticker_historical_cvar95_vnd:'CVaR vị thế quy VND (lịch sử)',remaining_position_budget:'Ngân sách vị thế còn lại',max_buy_quantity_at_reference:'Lô mua tối đa theo giá tham chiếu (không phải khuyến nghị)',settled_sell_quantity:'Cổ phiếu đã về, chưa bị giữ chỗ',max_odd_lot_shares_at_observed_ask:'Sức mua lô lẻ theo giá bán TVSI'};tr.append(node('td','',labels[key]||key),node('td','mono',metricValue(m)),node('td','',m.quote_date),node('td','',m.formula+' · Tài khoản tiền ảo'));body.append(tr);}}for(const line of [...(q.warnings||[]),...(q.basis||[])])$('evidence-notes').append(node('p','help',line));$('evidence-notes').append(node('p','help','Đây là độ phủ của bộ chỉ tiêu đang tính, không phải chứng nhận đầy đủ mọi nguồn. Giao dịch cổ đông lấy từ nguồn tổng hợp CafeF, chưa đối chiếu từng công bố với sở giao dịch; báo cáo cũ có thể chưa có dữ liệu này. F247 RSS cung cấp mẫu thảo luận công khai theo tag, không đại diện tâm lý toàn thị trường; báo cáo cũ có thể chưa lưu nguồn này. Vĩ mô NSDP/NSO có kỳ số liệu và độ trễ riêng; không dùng số tháng, số quý và số bình quân năm thay thế cho nhau. Xem cảnh báo và nguồn của lượt đã chọn.'));renderNewsCoverage(q.news_coverage);renderMarketNews(q.market_news);renderSourceEvidence(q.sources);renderQuoteEvidence(q.valuation_reconciliation);renderBankEvidence(q.bank_reconciliation);renderInsiderEvidence(q.insider_dealings);renderSocialEvidence(q.domestic_social);const handoffs=Object.values(data.handoffs||{});if(handoffs.length){$('evidence-notes').append(node('h3','','Chuyển giao dữ liệu giữa các vai trò'));for(const receipt of handoffs)$('evidence-notes').append(node('p','help',receipt.role+' · '+receipt.metric_count+' chỉ tiêu đã cung cấp, '+receipt.available_metrics+' có số liệu · snapshot '+receipt.snapshot_fingerprint.slice(0,12)+'…'));$('evidence-notes').append(node('p','help','Biên nhận xác minh đầu vào đã cung cấp; không chứng nhận mọi nhận định đầu ra đều đúng.'));}for(const [kind,checks]of Object.entries(q.financial_reconciliation||{}))for(const [field,proof]of Object.entries(checks))$('evidence-notes').append(node('p','help','Đối soát '+kind+'/'+field+': '+proof.basis+' · '+proof.checks.map(c=>c.year+' ('+c.basis+')').join(', ')));const grounding=data.grounding?.['Sentiment Analyst'];if(grounding?.validated)$('evidence-notes').append(node('p','help','Biên nhận Sentiment Analyst: '+grounding.readback.news_count+' tiêu đề có mã, ngày và ID nguồn khớp.'));const quality=data.report_quality;if(quality?.execution_blocking_roles?.length)$('decision-card').append(node('p','warning-text','Chưa đủ lập luận để tạo lệnh: '+quality.execution_blocking_roles.join(', ')+'. Cần hoàn tất các vai trò này rồi đánh giá lại.'));renderDecisionCard($('decision-card'),data);const u=data.usage||{};$('usage-summary').textContent=!Array.isArray(u.items)?'Báo cáo này chưa lưu biên nhận usage; không suy ra request hoặc token bằng 0.':'Input đã báo: '+formatNumber(u.reported_input_tokens)+' token · Output đã báo: '+formatNumber(u.reported_output_tokens)+' token · '+(u.unreported_requests??'chưa rõ số')+' request chưa có bộ đếm. Input đọc từ cache provider (nếu có báo): '+formatNumber(u.reported_cached_input_tokens)+'. Token được báo không phải phần trăm hạn mức gói.';const table=node('table');const head=node('tr');for(const title of ['Vai trò','Lượt gọi backend','Cache hit'])head.append(node('th','',title));table.append(head);for(const [role,r]of Object.entries(u.roles||{})){const tr=node('tr');tr.append(node('td','',role),node('td','mono',r.calls),node('td','mono',r.cache_hits));table.append(tr);}renderProviderUsage(u,table);}
async function refreshPaper(){return window.PaperMarket?.refresh();}
$('paper-refresh').onclick=guard(refreshPaper);

function sourceTime(value){
 if(!value||value==='unavailable')return null;
 if(/^\d{4}-\d{2}-\d{2}$/.test(String(value)))return String(value).split('-').reverse().join('/');
 const parsed=new Date(value);
 return Number.isNaN(parsed.getTime())?String(value):parsed.toLocaleString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh'});
}

function renderSourceEvidence(sources){
 const host=$('evidence-notes');
 const list=node('details');list.append(node('summary','','Nguồn dữ liệu · '+(sources||[]).length+' biên nhận'));
 list.append(node('p','help','Ngày truy xuất/quan sát là lúc ghi nhận nguồn, khác với kỳ số liệu và ngày công bố trong bảng phía trên.'));
 for(const source of sources||[]){
  const item=node('section');
  const names={prices:'Giá và khối lượng · Vietcap',news:'Tin doanh nghiệp · Vietcap',benchmark:'Chỉ số VNINDEX · Vietcap',fields:'Danh mục chỉ tiêu BCTC · Vietcap',income:'Báo cáo kết quả kinh doanh · Vietcap',balance:'Bảng cân đối kế toán · Vietcap',cash:'Báo cáo lưu chuyển tiền tệ · Vietcap',valuation:'Thống kê tỷ số tài chính · Vietcap',company_details:'Hồ sơ doanh nghiệp · Vietcap','VSDC registered-share history':'Lịch sử đăng ký cổ phiếu · VSDC','DIV published NHNN briefing':'Thông tin điều hành NHNN · DIV','Vietcombank reference FX':'Tỷ giá tham khảo · Vietcombank','CafeF shareholder dealings':'Giao dịch cổ đông/người nội bộ · CafeF','F247 public community RSS sample':'Mẫu thảo luận cộng đồng · F247 RSS'};
  const label=names[source.name]||source.name||'Nguồn chưa có tên';
  let url=null;try{const parsed=new URL(source.url||source.source_url);if(['https:','http:'].includes(parsed.protocol)&&!parsed.username&&!parsed.password)url=parsed.href;}catch{}
  const title=node(url?'a':'strong',url?'source-link':'',label);if(url)title.href=url;item.append(title);
  const retrieved=sourceTime(source.retrieved_at),observed=sourceTime(source.observed_at),published=sourceTime(source.published_at||source.published);
  if(retrieved)item.append(node('p','help','Truy xuất: '+retrieved));
  if(observed)item.append(node('p','help','Quan sát: '+observed));
  if(published)item.append(node('p','help','Công bố: '+published));
  if(!retrieved&&!observed)item.append(node('p','warning-text','Chưa lưu thời điểm truy xuất/quan sát.'));
  if(!url)item.append(node('p','help','Chưa có liên kết nguồn hợp lệ.'));
  list.append(item);
 }
 if(!(sources||[]).length)list.append(node('p','help','Báo cáo này chưa lưu biên nhận nguồn.'));
 host.append(list);
}

function renderNewsCoverage(data){
 const host=$('evidence-notes');host.append(node('h3','','Phạm vi tin doanh nghiệp'));
 if(!data){host.append(node('p','help','Báo cáo cũ chưa lưu cửa sổ và giới hạn bài; không suy ra đã lấy đủ tin.'));return;}
 const status={available:'Đã nhận mẫu tin',partial:'Mới nhận một phần; có lỗi nguồn',unavailable:'Nguồn không khả dụng',empty_sample:'Mẫu tin rỗng'};
 host.append(node('p',['partial','unavailable'].includes(data.status)?'warning-text':'help',(status[data.status]||'Chưa rõ trạng thái nguồn')+' · '+(data.start_date||'Chưa rõ ngày')+' → '+(data.end_date||'Chưa rõ ngày')));
 host.append(node('p','help','Giữ '+formatNumber(data.items_retained)+' bài · giới hạn '+formatNumber(data.article_limit)+' bài · nhận '+formatNumber(data.pages_received)+' trang.'));
 if(data.limit_reached)host.append(node('p','warning-text','Đã chạm giới hạn bài cấu hình; có thể còn tin chưa được đọc.'));
 host.append(node('p','help',data.coverage||'Mẫu tiêu đề và tóm tắt trong phạm vi nguồn.'));
 if(data.issuer)host.append(node('p','help','Công bố Petrolimex giữ '+formatNumber(data.issuer.items_in_snapshot)+' bài · Vietcap giữ '+formatNumber(data.aggregator?.items_retained)+' bài trước khi gộp.'));
}

function renderMarketNews(data){
 if(!data)return;const host=$('evidence-notes');host.append(node('h3','','Tin tài chính & thị trường · VnEconomy RSS'));
 const records=data.records||[];
 host.append(node('p','help','Một nhà xuất bản, ba feed tài chính/chứng khoán/kinh tế thế giới. Mẫu tin thứ cấp, chưa đọc toàn văn; không thay cho số liệu chuẩn hoặc công cụ tin quốc tế của TradingAgents.'));
 host.append(node('p','help','Trạng thái: '+({available:'Đã nhận mẫu',partial:'Nguồn chưa đầy đủ',withheld:'Giữ lại do chưa đủ mốc thời gian',unavailable:'Nguồn không khả dụng',empty_sample:'Mẫu rỗng'}[data.status]||'Chưa rõ')+' · '+records.length+' bài đã cấp vào context · giới hạn '+formatNumber(data.article_limit)+' · nhìn lại '+formatNumber(data.look_back_days)+' ngày.'));
 if(data.omitted_count>0)host.append(node('p','help','Còn '+formatNumber(data.omitted_count)+' bài trong mẫu chưa đưa vào context theo giới hạn cấu hình.'));
 if(!records.length)host.append(node('p','warning-text','Chưa có mẫu đủ điều kiện trong snapshot này; có thể thiếu nguồn hoặc chưa có vintage đúng ngày, không có nghĩa thị trường không có tin.'));
 else{const details=node('details');details.append(node('summary','','Xem '+records.length+' tiêu đề và tóm tắt nguồn'));
  for(const row of records){const item=node('section');const link=node('a','source-link',row.title);link.href=row.url;item.append(link,node('p','help','VnEconomy · công bố '+(sourceTime(row.published)||'chưa rõ')+' · quan sát lần đầu '+(sourceTime(row.first_observed_at)||'chưa rõ')),node('p','',row.excerpt||'Nguồn không cung cấp tóm tắt.'),node('p','help',(row.excerpt_truncated?'Tóm tắt RSS đã giới hạn.':'Chỉ phần tóm tắt RSS.')));details.append(item);}host.append(details);}
 for(const warning of data.warnings||[])host.append(node('p','warning-text',warning));
}

function renderProviderUsage(usage,roleTable){
 const providers=new Map();
 for(const item of usage.items||[]){
  const provider=item.provider||'unknown';
  if(!providers.has(provider))providers.set(provider,{requests:0,input:0,output:0,inputKnown:0,outputKnown:0});
  const row=providers.get(provider);row.requests++;
  for(const [name,key]of [['input','input_tokens'],['output','output_tokens']])if(Number.isFinite(item.tokens?.[key])){row[name]+=item.tokens[key];row[name+'Known']++;}
 }
 const host=$('usage-details');host.replaceChildren();
 host.append(node('h3','','Lượt gọi thực tế theo nhà cung cấp'));
 if(!providers.size)host.append(node('p','help','Báo cáo này chưa lưu chi tiết provider; không thể xác nhận phân bổ từ cấu hình hiện tại.'));
 else{
  const table=node('table');const head=node('thead');const titles=node('tr');for(const title of ['Nhà cung cấp','Request đã lưu','Input token','Output token'])titles.append(node('th','',title));head.append(titles);table.append(head);const body=node('tbody');
  for(const [provider,row]of providers){const tr=node('tr');const token=name=>row[name+'Known']?formatNumber(row[name])+(row[name+'Known']<row.requests?' · một phần':''):'Chưa có bộ đếm';tr.append(node('td','',providerNames[provider]||provider),node('td','mono',row.requests),node('td','mono',token('input')),node('td','mono',token('output')));body.append(tr);}table.append(body);host.append(table);
 }
 host.append(node('p','help','Số request khác số vai trò: vòng công cụ, phản tư và lỗi có thể làm tăng lượt gọi. Bảng này tổng hợp biên nhận đã lưu, không tự cộng các lần thất bại thiếu biên nhận. Cache hit của ứng dụng không gọi backend. Token không phải chi phí hoặc phần trăm hạn mức gói.'));
 host.append(node('h3','','Chi tiết theo vai trò'),roleTable);
}

function renderInsiderEvidence(data){
 if(!data)return;
 const host=$('evidence-notes');host.append(node('h3','','Giao dịch cổ đông và người nội bộ'));
 host.append(node('p','help',(data.records?.length??0)+' dòng được lưu · trạng thái '+({available:'Có dữ liệu',corroborated_results:'Kết quả lịch sử đã đối chiếu',partial:'Nguồn chưa đầy đủ',cached_source_error:'Dùng dữ liệu lưu — lỗi cập nhật',withheld:'Chưa đủ dữ liệu đúng thời điểm',unavailable:'Chưa lấy được nguồn'}[data.status]||data.status)+'. Ngày công bố ban đầu không chứng minh ngày thị trường biết kết quả. Đăng ký không phải thực hiện; ESOP không phải mua khớp lệnh. Nguồn không cung cấp giá thực hiện.'));
 if(!data.records?.length)return;
 const details=node('details');details.append(node('summary','','Xem toàn bộ '+data.records.length+' dòng nguồn đã lưu'));
 const table=node('table','insider-table');const head=node('tr');for(const title of ['Cá nhân / tổ chức','Vai trò','Phương thức / ghi chú','Công bố ban đầu','Kỳ đăng ký','Mua / bán đăng ký','Ngày kết thúc kết quả','Mua / bán báo cáo'])head.append(node('th','',title));table.append(head);
 const notesVi={"Before + reported buy - reported sell differs from after; corporate actions/other changes not reconciled": "Sở hữu trước + mua − bán chưa khớp sở hữu sau; chưa đối soát quyền và thay đổi khác.", "Reversed registration window retained as source error; no date repair; exclude from active-plan sizing": "Ngày bắt đầu đăng ký sau ngày kết thúc: giữ lỗi nguồn, không sửa ngày và không tính vào đăng ký còn hiệu lực.", "Source announcement date unknown": "Chưa xác định ngày công bố ban đầu.", "Dated result has missing buy/sell quantity; dated volume totals are incomplete": "Kết quả có ngày nhưng thiếu khối lượng mua/bán; chưa thể tính tổng đầy đủ.", "Source result date is after analysis cutoff; reported quantities are not counted in dated result subtotals": "Ngày kết quả sau thời điểm phân tích; không tính khối lượng này vào tổng kết quả.", "Reported real volume has no completed date; exclude from dated totals": "Có khối lượng báo cáo nhưng thiếu ngày hoàn tất; không đưa vào tổng theo kỳ.", "PublishedDate precedes completion; it cannot date publication of the completed result": "Ngày công bố nguồn sớm hơn ngày hoàn tất; không dùng nó làm ngày công bố kết quả."};
 const methods={esop:'ESOP',ownership_transfer:'Chuyển quyền sở hữu',rights_or_corporate_action:'Quyền mua / sự kiện doanh nghiệp',explicit_exchange_matched:'Khớp lệnh theo ghi chú nguồn',gift_or_inheritance:'Tặng cho / thừa kế',negotiated:'Thỏa thuận',unspecified:'Chưa rõ'};
 for(const r of data.records){const tr=node('tr');for(const value of [r.party,r.role,(methods[r.mechanism]||r.mechanism)+' · '+(r.note||''),r.source_announcement_date||'Chưa rõ',(r.plan_begin||'?')+' → '+(r.plan_end||'?')+(r.plan_window_valid===false?' · Kỳ không hợp lệ':''),formatNumber(r.planned_buy)+' / '+formatNumber(r.planned_sell),(r.reported_result_end||'Chưa rõ')+(r.result_published?' · công bố '+r.result_published:''),formatNumber(r.reported_buy)+' / '+formatNumber(r.reported_sell)])tr.append(node('td','',value||'Chưa rõ'));table.append(tr);if(r.quality_notes?.length){const note=node('tr');const td=node('td','warning-text',r.quality_notes.map(n=>notesVi[n]||n).join('; '));td.colSpan=8;note.append(td);table.append(note);}}
 const wrap=node('div','table-wrap');wrap.append(table);details.append(wrap);host.append(details);
}

function renderSocialEvidence(data){
 if(!data)return;
 const host=$('evidence-notes');const rows=data.records||[];const selected=new Set((data.context_records||[]).map(r=>r.id));
 host.append(node('h3','','Thảo luận cộng đồng Việt Nam · F247 RSS'));
 const status={available:'Đã lấy mẫu',partial:'Nguồn chưa đầy đủ',cached_source_error:'Dùng dữ liệu lưu — lỗi cập nhật',withheld:'Chưa có phiên bản đúng thời điểm',unavailable:'Chưa lấy được nguồn'}[data.status]||data.status;
 host.append(node('p','help',status+' · '+rows.length+' chủ đề trong kỳ, '+selected.size+' chủ đề có nhắc mã được cấp vào context. Trích bài đầu; chưa đọc bình luận/hình ảnh. Tag có thể nói về doanh nghiệp khác. Nội dung là ý kiến chưa kiểm chứng, không phải dữ kiện tài chính hay khảo sát đại diện thị trường.'));
 if(data.retrieved_at)host.append(node('p','help','Nguồn được lấy: '+new Date(data.retrieved_at).toLocaleString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh'})+'. Ngày RSS không chứng minh ngày sửa nội dung.'));
 if(!rows.length){host.append(node('p','warning-text','Chưa có mẫu thảo luận trong dữ liệu đã lưu; không đồng nghĩa không có thảo luận hoặc tâm lý trung lập.'));return;}
 const details=node('details');details.append(node('summary','','Xem '+rows.length+' chủ đề và trích đoạn đã lưu'));
 for(const r of rows){const item=node('section');const a=node('a','source-link',r.title);a.href=r.url;item.append(a,node('p','help',new Date(r.published).toLocaleString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh'})+' · '+(r.relevance==='tag_only_unverified'?'Chỉ gắn tag, trích đoạn chưa nhắc mã':r.relevance==='related_company_or_ambiguous'?'Đang nói về doanh nghiệp liên quan/khác mã; ngoài context trực tiếp':'Có nhắc mã trong tiêu đề/trích đoạn, chưa xác minh nội dung')+' · '+(selected.has(r.id)?'Đã cấp vào context':'Lưu để đối chiếu, ngoài mẫu context')),node('p','',r.excerpt),node('p','help',r.excerpt_truncated?'Trích đoạn đã cắt theo giới hạn nguồn; xem bài gốc để đọc tiếp.':'Phần mô tả RSS; không bao gồm toàn bộ chủ đề.'));details.append(item);}
 host.append(details);
}

function renderBankEvidence(proof){
 if(!proof)return;const host=$('evidence-notes');host.append(node('h3','','Đối soát chỉ tiêu ngân hàng'));
 host.append(node('p','help','Dư nợ/tiền gửi kế toán không phải LDR theo quy định NHNN. CIR TTM tự tính dùng quý liên tiếp đối chiếu với báo cáo năm. Các tỷ số nguồn NIM/CASA/nợ xấu được giữ riêng; chưa đối soát phương pháp và cửa sổ tính từ thuyết minh. Dấu âm của chi phí/dự phòng nguồn không có nghĩa chi phí kinh tế âm.'));
 host.append(node('p',proof.loan_net_reconciliation?.verified?'help':'warning-text',proof.loan_net_reconciliation?.verified?'Đã đối chiếu: dư nợ trước dự phòng + dự phòng có dấu = dư nợ sau dự phòng.':'Chưa đối chiếu được dự phòng với dư nợ gộp/thuần; không suy ra tỷ lệ dự phòng.'));
}

function renderQuoteEvidence(proof){
 const comparison=proof?.quote_comparison;if(!comparison)return;
 const host=$('evidence-notes');host.append(node('h3','','Đối chiếu giá dùng cho định giá'));
 host.append(node('p',proof.marketcap_price_aligned?'help':'warning-text','Giá đóng cửa chuẩn '+(comparison.canonical_date||'chưa rõ ngày')+': '+formatNumber(comparison.canonical_close)+' VND/cp. Giá hồ sơ nguồn: '+formatNumber(comparison.provider_price)+' VND/cp; vốn hóa/số cổ phiếu nguồn suy ra '+formatNumber(comparison.provider_implied_price)+' VND/cp.'));
 host.append(node('p','help','Hồ sơ được quan sát '+(comparison.provider_observed_at?new Date(comparison.provider_observed_at).toLocaleString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh'}):'chưa rõ')+'. Chưa có thời điểm cập nhật giá hồ sơ; ngày quan sát không phải ngày của mức giá.'));
 if(comparison.matching_prior_canonical_dates?.length)host.append(node('p','help','Giá suy ra trùng đóng cửa các phiên: '+comparison.matching_prior_canonical_dates.join(', ')+'. Trùng giá chưa chứng minh nguồn bị trễ hoặc có điều chỉnh.'));
 const shares=proof.registered_share_reconciliation;
 if(shares?.verified){
  const dated=shares.source_basis==='dated_registration_notice';
  const basis=dated?'công bố VSDC ngày '+sourceTime(shares.notice_published):'số cổ phiếu hồ sơ hiện tại';
  host.append(node('p','help','Đã đối chiếu '+formatNumber(shares.registered_shares)+' cổ phiếu đăng ký với '+basis+' và vốn điều lệ kỳ '+shares.statement_period+'. Cổ phiếu quỹ và vốn ưu đãi được báo cáo bằng 0. Vốn hóa tính bằng giá đóng cửa chuẩn × cơ sở cổ phiếu đã đối chiếu. Chưa loại trừ mua lại chưa công bố sau kỳ báo cáo.'));
  const a=node('a','source-link',dated?'Xem công bố VSDC':'Xem hồ sơ đăng ký VSDC');
  a.href=dated?shares.notice_url:shares.source_url;host.append(a);
 }
 if(!proof.marketcap_price_aligned)host.append(node('p','warning-text',shares?.verified?'Giá/vốn hóa hồ sơ vẫn chưa khớp; không dùng P/E/P/B nguồn thay cho tỷ số tính riêng từ cơ sở cổ phiếu đã đối chiếu.':'Giá nguồn chưa khớp và chưa đủ đối chiếu cổ phiếu độc lập: giữ thiếu định giá liên quan.'));
}


function dataKeyStatus(provider,configured){
 return configured?'Đã cấu hình khóa trên máy':provider==='fred'?'Chưa có khóa · có thể dùng nguồn công khai':'Chưa cấu hình khóa';
}

function syncRolePicker(){
 const picker=$('report-role-picker');if(!picker)return;
 picker.replaceChildren();for(const [,team,roles]of workflowGroups()){const group=document.createElement('optgroup');group.label=team;for(const role of roles)group.append(new Option(role,role));picker.append(group);}
 picker.value=state.selectedRole;picker.onchange=()=>selectRole(picker.value,true);
}

function paperOrderStatus(proposal){
 const panel=node('div','report-paper-status');
 const status=node('p','help','Đang đọc trạng thái từ sổ lệnh…');
 status.setAttribute('aria-live','polite');
 const review=node('button','button primary','Xem và duyệt lệnh ảo');
 review.type='button';review.hidden=true;
 const open=node('button','button subtle','Mở danh mục tiền ảo');
 open.type='button';open.onclick=()=>navigate('paper');
 const refresh=node('button','button subtle','Làm mới trạng thái');
 refresh.type='button';refresh.onclick=()=>load();
 const actions=node('div','key-actions');actions.append(review,open,refresh);
 panel.append(status,actions);
 const labels={
  PROPOSED:'Đang chờ bạn duyệt',APPROVED:'Đã gửi vào bộ mô phỏng · đang theo dõi khớp',
  FILLED:'Đã khớp mô phỏng',EXPIRED:'Đã hết hạn',PARTIAL_EXPIRED:'Khớp một phần · phần còn lại hết hạn',
  REJECTED:'Đã từ chối',CANCELED:'Đã hủy',MARGIN:'Không đủ tiền ảo để khớp'
 };
 let checking=false;
 async function load(){
  if(checking)return;
  checking=true;refresh.disabled=true;review.hidden=true;
  try{
   const book=await api('paper_snapshot');
   const order=book.orders?.find(row=>row.id===proposal.id);
   if(!order){status.textContent='Không tìm thấy lệnh này trong sổ hiện tại.';return;}
   const filled=order.result?.filled_quantity;
   status.textContent=(labels[order.status]||order.status)+(filled?' · '+formatNumber(filled)+' cổ phiếu ở '+formatNumber(order.result.fill_price)+' đ/cp':'');
   review.hidden=order.status!=='PROPOSED';review.disabled=state.busy;
  }catch{status.textContent='Chưa đọc được trạng thái từ sổ lệnh.';}
  finally{checking=false;refresh.disabled=false;}
 }
 review.onclick=guard(async()=>{
  review.disabled=true;
  try{
   const result=await api('paper_review',{id:proposal.id});
   if(!result.cancelled)notice(result.message,'success');
  }finally{await load();}
 });
 void load();
 return panel;
}

function reportCoverageReview(data){
 const review=data?.buy_coverage_review;
 if(review?.coverage?.meets_minimum!==true)return null;
 const panel=node('section','role-execution');
 panel.append(node('h3','','Dữ liệu đã đạt ngưỡng xét mua'));
 panel.append(node('p','help','Đã kiểm tra lại dữ liệu lưu ngày '+review.analysis_date+'. Chạy phân tích mới để Portfolio Manager đánh giá lại.'));
 const window=review.coverage.insider_window;
 const count=window?.issuer_index?.publication_titles_reviewed;
 if(window?.verified_empty_public_sample&&Number.isInteger(count)&&count>0){
  panel.append(node('p','help','Đã rà '+formatNumber(count)+' tiêu đề công bố của doanh nghiệp trong mẫu '+window.start+' đến '+window.end+'.'));
 }
 for(const limitation of review.coverage.limitations||[])panel.append(node('p','help',limitation));
 return panel;
}

function historicDataBlock(data,coverageReview){
 const proposal=data.paper_proposal,gaps=data.buy_coverage?.missing;
 if(!coverageReview||proposal?.status!=='BLOCKED'||!gaps?.length)return false;
 return proposal.reason==='Không đủ dữ liệu để xét mua: '+gaps.join('; ');
}

function historicDecision(data,proposal){
 const details=node('details','help');
 details.append(node('summary','','Xem lý do chặn của lượt đã lưu'));
 if(data.decision?.execution?.rationale)details.append(node('p','',data.decision.execution.rationale));
 if(proposal.reason&&proposal.reason!==data.decision?.execution?.rationale)details.append(node('p','',proposal.reason));
 return details;
}

function renderDecisionCard(card,data){
 const coverageReview=reportCoverageReview(data);
 const proposal=data.paper_proposal,d=data.decision;
 const archived=historicDataBlock(data,coverageReview);
 if(coverageReview)card.prepend(coverageReview);
 if(d){
  card.append(node('span','badge',d.rating));
  if(!archived)card.append(node('p','',d.executive_summary),node('p','help',d.execution.rationale));
  card.append(node('p','help',d.execution.action==='Hold'
   ? (archived?'Lượt đã lưu giữ nguyên tài khoản và không tạo lệnh.':'Hành động giữ nguyên tài khoản, không tạo lệnh.')
   : 'Đề xuất '+d.execution.action+' · '+d.execution.quantity+' cp · '+formatNumber(d.execution.limit_price)+' VND/cp'));
  if(!archived&&d.execution.data_gaps?.length)card.append(node('p','warning-text','Cần xác minh '+d.execution.data_gaps.join('; ')));
 }else card.append(node('p','help','Chưa có quyết định có thể tạo lệnh.'));
 if(archived)card.append(historicDecision(data,proposal));
 else if(proposal?.id)card.append(paperOrderStatus(proposal));
 else if(proposal)card.append(node('p',proposal.status==='BLOCKED'?'warning-text':'help','Tiền ảo · '+proposal.status+(proposal.reason?' · '+proposal.reason:'')));
}

function executionSummary(data){
 const decision=data?.decision,intent=decision?.execution;
 if(!intent){
  if(data?.paper_proposal?.status!=='BLOCKED')return null;
  const section=node('section','role-execution');
  section.setAttribute('aria-label','Quyết định tiền ảo trong báo cáo');
  const coverageReview=reportCoverageReview(data);
  if(coverageReview)section.append(coverageReview);
  section.append(node('h3','','Chưa có quyết định để duyệt'));
  if(historicDataBlock(data,coverageReview))section.append(historicDecision(data,data.paper_proposal));
  else section.append(node('p','warning-text',data.paper_proposal.reason||'Đề xuất giao dịch đang bị chặn.'));
  return section;
 }
 if(!['Buy','Sell','Hold'].includes(intent.action)||!Number.isInteger(intent.quantity)||intent.quantity<0)return null;
 if(intent.action==='Hold'?(intent.quantity!==0||intent.limit_price!=null):(intent.quantity<1||(intent.quantity>=100&&intent.quantity%100!==0)||!Number.isFinite(intent.limit_price)||intent.limit_price<=0))return null;
 const section=node('section','role-execution');section.setAttribute('aria-label','Quyết định tiền ảo trong báo cáo');
 const coverageReview=reportCoverageReview(data);
 const proposal=data.paper_proposal;
 const archived=historicDataBlock(data,coverageReview);
 if(coverageReview)section.append(coverageReview);
 section.append(node('h3','',archived?'Quyết định của lượt đã lưu':'Quyết định tiền ảo'));
 const grid=node('dl','execution-grid');
 const values=[['Đánh giá đầu tư',decision.rating||'Chưa có đánh giá'],['Hành động',intent.action==='Hold'?'Hold · Không tạo lệnh':intent.action==='Buy'?'Buy · Đề xuất mua':'Sell · Đề xuất bán'],['Khối lượng',formatNumber(intent.quantity)+' cổ phiếu'],['Giá giới hạn',intent.action==='Hold'?'Không áp dụng':Number.isFinite(intent.limit_price)?formatNumber(intent.limit_price)+' VND/cp':'Chưa có giá hợp lệ']];
 for(const [label,value]of values){const item=node('div');item.append(node('dt','',label),node('dd','',value));grid.append(item);}section.append(grid);
 if(!archived&&intent.rationale)section.append(node('p','',intent.rationale));
 if(archived)section.append(historicDecision(data,proposal));
 else if(proposal?.status==='BLOCKED')section.append(node('p','warning-text','Đề xuất bị chặn. '+(proposal.reason||'Cần kiểm tra dữ liệu và điều kiện giao dịch.')));
 else if(intent.action==='Hold')section.append(node('p','help','Không có lệnh để duyệt trong quyết định này.'));
 else if(proposal?.status==='DISABLED')section.append(node('p','help','Lượt phân tích này không dùng tài khoản tiền ảo.'));
 else if(proposal?.id)section.append(paperOrderStatus(proposal));
 else section.append(node('p','help','Báo cáo chưa có đề xuất trong sổ lệnh tiền ảo.'));
 return section;
}
