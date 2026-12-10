// Presentation only: growth sheets join the visible page or chat quota. Floating dialogs stay centered in Noir.
let lastFrame=null,lastWidth=0;const GUTTER=20;   // 0.30.84 r2 (chairman 11-29): a floating card keeps ≥ 20 px to every viewport edge (test/p0384-edges.mjs)
const nativeGrowTokens=new WeakMap();
const $=id=>document.getElementById(id);
const visible=n=>n&&!n.hidden&&(n.id==='sheet'?document.body.dataset.sheet==='1':n.tagName==='DIALOG'?n.open:n.getClientRects().length>0&&getComputedStyle(n).visibility!=='hidden');
export function layoutPopups(roots) {
 const vv=globalThis.visualViewport,edgeTop=vv?.offsetTop||0,edgeBottom=edgeTop+(vv?.height||innerHeight),s=$('stage')?.getBoundingClientRect(),r=$('rm')?.getBoundingClientRect(),c=document.querySelector('.composer')?.getBoundingClientRect();
 if(r?.width>1)lastWidth=r.width;
 if(s?.width>1&&s.height>1)lastFrame={top:s.top,left:s.left,width:s.width,bottom:s.bottom};
 const frame=lastFrame||{top:Math.max(edgeTop,document.querySelector('.top')?.getBoundingClientRect().bottom||60),left:0,width:innerWidth,bottom:edgeBottom-16};
 const top=Math.max(edgeTop,frame.top),bottom=Math.min(edgeBottom,frame.bottom,c?.height>1&&c.top>top?c.top:edgeBottom),height=Math.max(44,bottom-top),width=Math.min(lastWidth||frame.width-2*GUTTER,frame.width-2*GUTTER);
 const settingsPage=$('settings'),settings=settingsPage&&!settingsPage.hidden;
 const settingsFrame=settings?settingsPage.getBoundingClientRect():null;
 const settingsFill=settings?getComputedStyle(settingsPage).backgroundColor:null;
 const quota=$('m5h')?.getBoundingClientRect(),bodyRect=document.body.getBoundingClientRect(),water=$('water');
 if(quota?.height>0){
  const floor=Math.max(0,bodyRect.bottom-quota.top)+'px';
  // Keep the water element's viewport observer while sharing its measured line with other shells.
  if(water&&water.style.getPropertyValue('--water-floor')!==floor)water.style.setProperty('--water-floor',floor);
  if(document.body.style.getPropertyValue('--water-floor')!==floor)document.body.style.setProperty('--water-floor',floor);
 }
 for(const root of roots){
  if(!visible(root))continue;
  const biometric=root.matches('.ajmodal.pkp,[data-popup-kind="grow"]');
  const settingsGrow=biometric||root.matches('#elev.secret,#sheet.auth-approval,.ajmodal.lqr');
  const settingsCenter=settings&&!settingsGrow&&root.matches('.ajmodal,#confirm');
  const responsive=root.matches('#term-sheetwrap,[data-note-sheet]');
  const grow=responsive?matchMedia(root.matches('[data-note-sheet]')?'(max-width:600px)':'(width < 700px)').matches
   :!settingsCenter&&(settingsGrow||root.matches('#sheet,.approval-special541,#elev,.ajmodal.sout:not(.sout-full)'));
  const system=grow?'grow':'center';
  if(root.dataset.popupSystem!==system)root.dataset.popupSystem=system;
  // Centered cards repaint their own --pg to Noir; their full-screen veil must
  // retain the *page* state colour, just like the microphone veil does.
  if(system==='center'){
   const pageColor=getComputedStyle(document.body).getPropertyValue('--pg').trim();
   if(root.style.getPropertyValue('--popup-veil-color')!==pageColor)root.style.setProperty('--popup-veil-color',pageColor);
  }
  // A moved into a Noir native B dialog still belongs to the current page state.
  if(system==='grow'&&root.closest('dialog:modal')){
   if(!nativeGrowTokens.has(root))nativeGrowTokens.set(root,['--pg','--ink'].map(k=>[k,root.style.getPropertyValue(k)]));
   const page=getComputedStyle(document.body);for(const[k,value]of [['--pg',page.getPropertyValue('--pg').trim()],['--ink',page.color]])if(root.style.getPropertyValue(k)!==value)root.style.setProperty(k,value);
  }else if(nativeGrowTokens.has(root)){for(const[k,value]of nativeGrowTokens.get(root))value?root.style.setProperty(k,value):root.style.removeProperty(k);nativeGrowTokens.delete(root);}
  // A Settings sheet grows from its visible page rather than the chat quota behind it.
  if(settings&&grow){
   if(root.style.getPropertyValue('--popup-grow-background')!==settingsFill)root.style.setProperty('--popup-grow-background',settingsFill);
  }else if(root.style.getPropertyValue('--popup-grow-background'))root.style.removeProperty('--popup-grow-background');
  const growBottom=settingsFrame?Math.min(edgeBottom,settingsFrame.bottom):quota?.height>0?Math.min(edgeBottom,quota.top):bottom;
  const cardHeight=grow?Math.max(44,growBottom-top):height;
  const settingCenter=settings&&!grow,viewLeft=vv?.offsetLeft||0,viewWidth=vv?.width||innerWidth;
  // iOS can blur a password input while its Paste menu is open. Use the live
  // keyboard viewport until it grows back, even if the reading floor moves.
  const secretKeyboard=grow&&root.matches('#elev.secret')&&document.documentElement.dataset.ios==='1'&&vv&&innerHeight-vv.height>120;
  const geometry=secretKeyboard?{
    top:edgeTop,left:viewLeft,width:viewWidth,height:vv.height,cardWidth:viewWidth,cardLeft:viewLeft,center:edgeTop+vv.height/2
  }:settingCenter?{top:edgeTop,left:viewLeft,width:viewWidth,height:edgeBottom-edgeTop,cardWidth:Math.min(30*parseFloat(getComputedStyle(document.documentElement).fontSize),viewWidth-2*GUTTER),center:(edgeTop+edgeBottom)/2}:{top,left:grow?0:frame.left,width:grow?innerWidth:frame.width,height:cardHeight,cardWidth:grow?innerWidth:width,cardLeft:grow?0:frame.left+(frame.width-width)/2,center:top+height/2};
  if(settingCenter)geometry.cardLeft=viewLeft+(viewWidth-geometry.cardWidth)/2;
  for(const[k,v]of Object.entries(geometry)){const prop='--popup-'+k.replace(/[A-Z]/g,m=>'-'+m.toLowerCase()),value=v+'px';if(root.style.getPropertyValue(prop)!==value)root.style.setProperty(prop,value);}
  // ontop's fixed approval stays in the browser top layer, but must not inherit
  // the centered native dialog's transformed containing block or overflow clip.
  if(root.matches('dialog:modal')&&root.querySelector(':scope>.ontop-float')){
   const value=root.getBoundingClientRect().height+'px';if(root.style.getPropertyValue('--popup-native-height')!==value)root.style.setProperty('--popup-native-height',value);
  }
  if(!root.classList.contains('aj-shared-popup'))root.classList.add('aj-shared-popup');
  const context=settings?'settings':'chat';if(root.dataset.popupContext!==context)root.dataset.popupContext=context;
 }
}
