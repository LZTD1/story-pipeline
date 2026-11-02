'use strict';
// Searchable selectors use the original select as the API/state source of truth.
(() => {
  for (const select of document.querySelectorAll('select[data-ai],#audioAiModel,#sunoModel')) {
    if (select.closest('[hidden]')) continue;
    const key = `story-model-favorites:${select.dataset.ai || select.id}`;
    const picker = document.createElement('details'); picker.className = 'model-picker';
    const summary = document.createElement('summary');
    const menu = document.createElement('div'); menu.className = 'model-menu';
    const search = document.createElement('input'); search.type = 'search'; search.placeholder = 'Поиск модели'; search.setAttribute('aria-label','Поиск модели');
    const list = document.createElement('div'); list.className = 'model-list';
    picker.append(summary,menu);menu.append(search,list);select.after(picker);select.hidden=true;
    const favorites = () => { try { const value=JSON.parse(localStorage.getItem(key)||'[]');return Array.isArray(value)?value:[]; } catch { return []; } };
    function refresh() {
      summary.textContent = select.selectedOptions[0]?.textContent || 'Выбрать модель';
      summary.title = select.value ? 'Модель: ' + select.value : '';
      list.replaceChildren();
      const saved=favorites();
      const query=search.value.toLowerCase();
      const options=[...select.options].filter(o=>(o.textContent+' '+o.value).toLowerCase().includes(query)).sort((a,b)=>Number(saved.includes(b.value))-Number(saved.includes(a.value)));
      for(const option of options){
        const row=document.createElement('div');row.className='model-row';
        const choose=document.createElement('button');choose.type='button';choose.textContent=option.textContent;choose.title=option.value;choose.disabled=option.disabled;
        choose.onclick=()=>{select.value=option.value;select.dispatchEvent(new Event('change',{bubbles:true}));picker.open=false;summary.focus();};
        const star=document.createElement('button');star.type='button';star.className='model-star';star.innerHTML='<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.8l2.5 5.2 5.7.8-4.1 4 1 5.7-5.1-2.7-5.1 2.7 1-5.7-4.1-4 5.7-.8z"/></svg>';star.setAttribute('aria-label','Избранное: '+option.textContent);star.setAttribute('aria-pressed',String(saved.includes(option.value)));
        star.onclick=()=>{const next=favorites();const i=next.indexOf(option.value);if(i<0)next.push(option.value);else next.splice(i,1);try{localStorage.setItem(key,JSON.stringify(next));}catch{}refresh();};
        row.append(choose,star);list.append(row);
      }
      if(!options.length)list.textContent='Модели не найдены';
    }
    search.oninput=refresh;select.addEventListener('change',refresh);
    picker.addEventListener('toggle',()=>{if(picker.open){refresh();search.focus();}});
    picker.addEventListener('keydown',e=>{if(e.key==='Escape'){picker.open=false;summary.focus();}});
    document.addEventListener('pointerdown',e=>{if(!picker.contains(e.target))picker.open=false;});
    new MutationObserver(refresh).observe(select,{childList:true,subtree:true});refresh();
  }
})();
