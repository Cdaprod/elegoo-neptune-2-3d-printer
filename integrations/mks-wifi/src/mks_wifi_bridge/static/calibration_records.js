async function request(path, options={}) {
  const response=await fetch(path,{credentials:'same-origin',...options});
  const body=await response.json();
  if(!response.ok)throw Error(typeof body.detail==='string'?body.detail:'Request rejected');
  return body;
}

export async function openCalibration(sha) {
  const base='/api/fabrication/calibration/'+sha;
  const info=await request(base);
  const dialog=document.createElement('dialog');
  dialog.style.cssText='width:min(900px,94vw);max-height:90vh;overflow:auto;background:#102333;color:#e1f4ff;border:1px solid #5285a0;padding:14px';
  const close=document.createElement('button');close.textContent='Close';close.onclick=()=>dialog.close();
  const title=document.createElement('h2');title.textContent='Precision calibration measurements';
  const identity=document.createElement('pre');identity.style.cssText='white-space:pre-wrap;overflow-wrap:anywhere';
  identity.textContent='Geometry '+info.geometry_revision+'\nG-code '+info.gcode_sha256+
    '\nEmbedded settings '+JSON.stringify(info.effective_settings.observed)+
    '\n'+info.snap_fit;
  const history=document.createElement('details');
  const summary=document.createElement('summary');summary.textContent='Saved observations ('+info.records.length+')';
  history.append(summary);
  for(const record of info.records){
    const saved=document.createElement('pre');saved.style.whiteSpace='pre-wrap';saved.textContent=JSON.stringify(record,null,2);
    history.append(saved);
    for(const photo of record.photo_sha256||[]){
      const link=document.createElement('a');link.href='/api/fabrication/artifacts/'+photo+'/original';
      link.textContent='Download photo '+photo.slice(0,12);history.append(link,document.createElement('br'));
    }
  }
  const form=document.createElement('form');
  const fields=document.createElement('div');fields.style.cssText='display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px';
  const inputs={};
  function field(host,label,type='text'){
    const wrap=document.createElement('label');wrap.style.cssText='display:flex;flex-direction:column;gap:3px';
    wrap.append(document.createTextNode(label));
    const input=document.createElement('input');input.type=type;wrap.append(input);host.append(wrap);return input;
  }
  for(const [key,nominal] of Object.entries(info.nominal)){
    const input=field(fields,key.replaceAll('_',' ')+' · nominal '+nominal);
    input.placeholder='Readings, comma separated';inputs[key]=input;
  }
  const resolution=field(form,'Instrument resolution (mm)', 'number');
  resolution.step='any';resolution.min='0.0001';resolution.required=true;
  const legibility=field(form,'Lettering legibility');
  const paint=field(form,'Paint fill result');
  const fit=field(form,'Fit and clearance observations');
  const notes=field(form,'Notes and instrument');
  const photo=field(form,'Photos (JPEG or PNG, up to 10 MiB each)','file');
  photo.accept='image/jpeg,image/png';photo.multiple=true;
  const submit=document.createElement('button');submit.type='submit';submit.textContent='Save observation';
  const status=document.createElement('p');status.setAttribute('role','status');
  form.prepend(fields);form.append(submit,status);
  form.onsubmit=async event=>{
    event.preventDefault();submit.disabled=true;
    try{
      const measurements={};
      for(const [key,input] of Object.entries(inputs)){
        if(!input.value.trim())continue;
        const readings=input.value.split(',').map(v=>Number(v.trim()));
        if(readings.some(v=>!Number.isFinite(v)||v<=0))throw Error('Invalid readings: '+key);
        measurements[key]=readings;
      }
      if(!Object.keys(measurements).length)throw Error('Enter at least one measured dimension');
      if(photo.files.length>10)throw Error('At most ten photos');
      const photos=[];
      for(const file of photo.files){
        if(file.size>10*1024**2)throw Error('Photo exceeds 10 MiB');
        const result=await request(base+'/photos',{method:'POST',body:file});
        photos.push(result.sha256);
      }
      await request(base,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
        measurements,instrument_resolution_mm:Number(resolution.value),legibility:legibility.value,
        paint_fill:paint.value,fit:fit.value,notes:notes.value,photo_sha256:photos
      })});
      status.textContent='Observation saved. Physical qualification remains an operator decision.';
      form.reset();
    }catch(error){status.textContent=error.message;}finally{submit.disabled=false;}
  };
  dialog.append(close,title,identity,history,form);
  dialog.addEventListener('close',()=>dialog.remove());
  document.body.append(dialog);dialog.showModal();
}
