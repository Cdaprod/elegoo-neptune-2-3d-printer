/* On-demand G-code inspection: native-quality silhouette without idle GPU redraws. */
import * as THREE from "/static/vendor/three.module.js";
import { OrbitControls } from "/static/vendor/OrbitControls.js";

const MATERIALS = [0x9db5c6, 0x618eac, 0xdfb57e, 0xcbd9e2, 0xf28a60, 0xe8ce67, 0xab91df];

function connectedGeometry(model, center) {
  const buckets=Array.from({length:MATERIALS.length},()=>({positions:[],indices:[]}));
  for(const run of model.path_ranges){
    const spans=model.segments.slice(run.start,run.start+run.count);
    if(!spans.length)continue;
    const points=[spans[0].slice(0,3),...spans.map(s=>s.slice(3,6))];
    const closed=run.closed&&points[0].every((v,i)=>v===points.at(-1)[i]);
    if(closed)points.pop();
    const n=points.length;if(n<2)continue;
    const bucket=buckets[spans[0][7]];
    if(!bucket)continue;
    const base=bucket.positions.length/3;
    const half=Math.max(.075,Math.min(1.2,spans[0][6]/2));
    const height=Math.max(.03,Math.min(1.2,run.height||.2));
    for(let i=0;i<n;i++){
      const p=points[i],prev=points[i?i-1:closed?n-1:0],next=points[i+1<n?i+1:closed?0:n-1];
      const normal=(a,b)=>{const dx=b[0]-a[0],dy=b[1]-a[1],len=Math.hypot(dx,dy);return len>1e-8?[-dy/len,dx/len]:null;};
      let a=normal(prev,p),b=normal(p,next);a=a||b||[1,0];b=b||a;
      let nx=a[0]+b[0],ny=a[1]+b[1],len=Math.hypot(nx,ny);
      if(len<1e-6){nx=b[0];ny=b[1];len=1;}
      nx/=len;ny/=len;
      const miter=Math.min(1.75,1/Math.max(.01,nx*b[0]+ny*b[1]));
      for(const [side,z] of [[1,-height],[1,0],[-1,0],[-1,-height]]){
        bucket.positions.push(p[0]+side*nx*half*miter-center[0],p[2]+z-center[2],-(p[1]+side*ny*half*miter-center[1]));
      }
    }
    for(let i=0;i<(closed?n:n-1);i++)for(let j=0;j<4;j++){
      const a=base+i*4+j,b=base+i*4+(j+1)%4,c=base+((i+1)%n)*4+(j+1)%4,d=base+((i+1)%n)*4+j;
      bucket.indices.push(a,b,c,a,c,d);
    }
    if(!closed){const end=base+(n-1)*4;bucket.indices.push(base,base+2,base+1,base,base+3,base+2,end,end+1,end+2,end,end+2,end+3);}
  }
  return buckets.map(bucket=>{
    if(!bucket.positions.length)return null;
    const geometry=new THREE.BufferGeometry();
    geometry.setAttribute('position',new THREE.BufferAttribute(new Float32Array(bucket.positions),3));
    geometry.setIndex(bucket.indices);geometry.computeVertexNormals();return geometry;
  });
}

export function mountViewer(host, model) {
  const segments = Array.isArray(model.segments) ? model.segments : [];
  const surface=Array.isArray(model.surface_vertices)?model.surface_vertices:null;
  if ((!segments.length&&!surface?.length) || !Array.isArray(model.bounds)) throw new Error("No printable geometry available");
  const frameBounds=model.display_bounds||model.bounds;
  const lo = frameBounds[0], hi = frameBounds[1];
  const center = [(lo[0]+hi[0])/2, (lo[1]+hi[1])/2, (lo[2]+hi[2])/2];
  const span = Math.max(15, hi[0]-lo[0], hi[1]-lo[1], hi[2]-lo[2]);
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0a1928);
  scene.add(new THREE.HemisphereLight(0xe6f7ff, 0x213647, 2.1));
  const key = new THREE.DirectionalLight(0xfff2dc, 3);
  key.position.set(span*1.2, span*1.7, span);
  scene.add(key);
  const fill = new THREE.DirectionalLight(0x7bbfff, 1.2);
  fill.position.set(-span, span*.6, -span);
  scene.add(fill);
  const grid = new THREE.GridHelper(span*2.2, 12, 0x4b7f9d, 0x28465d);
  grid.position.y = lo[2]-center[2]-1.5;
  scene.add(grid);

  // Small previews can supersample; large toolpaths must preserve Pi 4 GPU headroom.
  const renderer = new THREE.WebGLRenderer({antialias:false, alpha:false, powerPreference:"low-power"});
  const dpr = Math.min(1, window.devicePixelRatio || 1);
  renderer.setPixelRatio(dpr);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.domElement.style.width = "100%";
  renderer.domElement.style.height = "100%";
  renderer.domElement.style.display = "block";
  renderer.domElement.style.touchAction = "none";
  renderer.domElement.setAttribute("aria-label", surface?"Interactive original STL surface":"Interactive reconstructed G-code extrusion model");
  host.replaceChildren(renderer.domElement);
  host.dataset.viewerPixelRatio = dpr.toFixed(2);
  const camera = new THREE.OrthographicCamera(-span,span,span,-span,0.1,span*25);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.12;
  controls.enablePan = true;
  controls.touches.ONE=THREE.TOUCH.ROTATE;controls.touches.TWO=THREE.TOUCH.DOLLY_PAN;
  controls.minZoom = 0.5;
  controls.maxZoom = 8;
  const containGesture=event=>{if(event.cancelable)event.preventDefault();event.stopPropagation();};
  const gestureEvents=["touchstart","touchmove","touchend","gesturestart","gesturechange","wheel"];
  for(const type of gestureEvents)renderer.domElement.addEventListener(type,containGesture,{passive:false});
  controls.target.set(0,0,0);

  const cylinder = new THREE.CylinderGeometry(1,1,1,10);
  const origin = new THREE.Vector3(0,1,0);
  const start = new THREE.Vector3(), end = new THREE.Vector3();
  const mid = new THREE.Vector3(), direction = new THREE.Vector3(), quaternion = new THREE.Quaternion();
  const matrix = new THREE.Matrix4(), scale = new THREE.Vector3();
  const meshes = [];
  if(surface){
    const values=new Float32Array(surface.length);
    for(let i=0;i<surface.length;i+=3){values[i]=surface[i]-center[0];values[i+1]=surface[i+2]-center[2];values[i+2]=-(surface[i+1]-center[1]);}
    const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(values,3));geometry.computeVertexNormals();
    const mesh=new THREE.Mesh(geometry,new THREE.MeshStandardMaterial({color:0x8ab4c7,roughness:.48,metalness:.15,side:THREE.DoubleSide}));scene.add(mesh);meshes.push(mesh);
  }
  const pipeline=surface?'source_surface':model.path_ranges?.length?'connected_sweep':'instanced_legacy';
  host.dataset.viewerPipeline=pipeline;
  if(pipeline==='connected_sweep'){
    connectedGeometry(model,center).forEach((geometry,category)=>{
      if(!geometry)return;
      const material=new THREE.MeshStandardMaterial({color:MATERIALS[category],roughness:.58,metalness:.11});
      const mesh=new THREE.Mesh(geometry,material);mesh.userData.feature=category;mesh.frustumCulled=false;scene.add(mesh);meshes.push(mesh);
    });
  }else{
  const groups = MATERIALS.map(()=>[]);
  for (const segment of segments) {
    const category = segment[7];
    if (Number.isInteger(category) && category>=0 && category<groups.length) groups[category].push(segment);
  }
  for (let category=0;category<groups.length;category++) {
    const group = groups[category];
    if (!group.length) continue;
    const material = new THREE.MeshStandardMaterial({
      color:MATERIALS[category], roughness:.58, metalness:.11
    });
    const mesh = new THREE.InstancedMesh(cylinder,material,group.length);
    mesh.frustumCulled = false;
    group.forEach((s,i)=>{
      start.set(s[0]-center[0],s[2]-center[2],-(s[1]-center[1]));
      end.set(s[3]-center[0],s[5]-center[2],-(s[4]-center[1]));
      mid.copy(start).add(end).multiplyScalar(.5);
      direction.copy(end).sub(start);
      const length = direction.length();
      quaternion.setFromUnitVectors(origin, direction.normalize());
      const radius = Math.max(.13, Math.min(1.2, Number(s[6])*.5 || .22));
      scale.set(radius,length,radius);
      matrix.compose(mid,quaternion,scale);
      mesh.setMatrixAt(i,matrix);
    });
    mesh.userData.feature=category;mesh.instanceMatrix.needsUpdate=true;
    scene.add(mesh);
    meshes.push(mesh);
  }

  }

  // One immutable line buffer, shared by all toolpath inspection ranges.
  const pathPositions=new Float32Array(segments.length*6);
  segments.forEach((s,i)=>{pathPositions.set([s[0]-center[0],s[2]-center[2],-(s[1]-center[1]),s[3]-center[0],s[5]-center[2],-(s[4]-center[1])],i*6);});
  const pathGeometry=new THREE.BufferGeometry();pathGeometry.setAttribute('position',new THREE.BufferAttribute(pathPositions,3));
  const pathIndex=new THREE.BufferAttribute(new Uint32Array(segments.length*2),1);
  pathGeometry.setIndex(pathIndex);
  const pathColors=new Float32Array(segments.length*6), palette=MATERIALS.map(c=>new THREE.Color(c));
  segments.forEach((s,i)=>{const c=palette[s[7]]||palette[0];pathColors.set([c.r,c.g,c.b,c.r,c.g,c.b],i*6);});
  pathGeometry.setAttribute('color',new THREE.BufferAttribute(pathColors,3));
  const paths=new THREE.LineSegments(pathGeometry,new THREE.LineBasicMaterial({vertexColors:true}));paths.visible=false;scene.add(paths);
  const section=new THREE.Plane(new THREE.Vector3(0,-1,0),0);
  const bottom=new THREE.Plane(new THREE.Vector3(0,1,0),0);
  const layerZ=[...new Set(segments.filter(s=>Math.abs(s[2]-s[5])<.001).map(s=>s[2]))].sort((a,b)=>a-b);
  let enabledFeatures=new Set(MATERIALS.map((_,i)=>i)),lastMode='shaded',lastFraction=1;
  function setFeatures(features){
    enabledFeatures=new Set(features);
    setPresentation(lastMode,lastFraction);
  }
  function layerFraction(z){
    if(!layerZ.length)return 0;
    const index=layerZ.reduce((best,v,i)=>Math.abs(v-z)<Math.abs(layerZ[best]-z)?i:best,0);
    return Math.min(1,(index+.5)/layerZ.length);
  }
  function setPresentation(mode='shaded',fraction=1){
    if(surface)mode='shaded';fraction=Math.max(0,Math.min(1,Number(fraction)||0));
    lastMode=mode;lastFraction=fraction;
    const toolpath=mode==='toolpath';for(const mesh of meshes)mesh.visible=!toolpath&&(surface||enabledFeatures.has(mesh.userData.feature));
    paths.visible=toolpath;
    if(toolpath){
      const layer=layerZ[Math.min(layerZ.length-1,Math.floor(fraction*layerZ.length))]??Infinity;
      let count=0;
      segments.forEach((s,i)=>{if(enabledFeatures.has(s[7])&&Math.min(s[2],s[5])<=layer+.001){
        pathIndex.array[count++]=i*2;pathIndex.array[count++]=i*2+1;
      }});
      pathIndex.needsUpdate=true;pathGeometry.setDrawRange(0,count);
    }
    section.constant=lo[2]-center[2]+(hi[2]-lo[2])*fraction;
    if(mode==='singlelayer'&&layerZ.length){
      const index=Math.min(layerZ.length-1,Math.floor(fraction*layerZ.length));
      const z=layerZ[index], previous=index?layerZ[index-1]:lo[2]-.2;
      section.constant=z-center[2]+.001;bottom.constant=-(previous-center[2])+.001;
      renderer.clippingPlanes=[section,bottom];host.dataset.viewerLayer=String(index+1)+' / '+layerZ.length+' · Z '+z.toFixed(2)+' mm';
    }else{renderer.clippingPlanes=mode==='layers'?[section]:[];delete host.dataset.viewerLayer;}
    host.dataset.viewerPresentation=mode;host.dataset.viewerRange=String(fraction);invalidate();
  }

  let resolveReady,rejectReady;
  const ready=new Promise((resolve,reject)=>{resolveReady=resolve;rejectReady=reject;});
  let disposed=false,frame=0,interacting=false,drawing=false,settleUntil=0,renderFrames=0;
  function schedule() {
    if(!disposed&&!frame&&!document.hidden)frame=requestAnimationFrame(draw);
  }
  function invalidate() {
    settleUntil=Math.max(settleUntil,performance.now()+450);
    schedule();
  }
  function onControlsChange() {
    // OrbitControls.update emits 'change' inside draw(); avoid duplicate RAF loops.
    if(!drawing)invalidate();
  }
  function onControlsStart() {interacting=true;invalidate();}
  function onControlsEnd() {interacting=false;invalidate();}
  controls.addEventListener("change",onControlsChange);
  controls.addEventListener("start",onControlsStart);
  controls.addEventListener("end",onControlsEnd);

  let fitSpan=span;
  function setView(name) {
    // Consume residual damping before restoring a deterministic camera.
    controls.enableDamping=false;controls.update();controls.enableDamping=true;
    const frame=name==='all'?model.bounds:frameBounds;
    fitSpan=Math.max(15,...frame[1].map((v,i)=>v-frame[0][i]));
    controls.target.set((frame[0][0]+frame[1][0])/2-center[0],
      (frame[0][2]+frame[1][2])/2-center[2],-((frame[0][1]+frame[1][1])/2-center[1]));
    const offset=name==='top'?new THREE.Vector3(0,fitSpan*2.7,.01):name==='front'?
      new THREE.Vector3(0,fitSpan*.15,fitSpan*2.6):new THREE.Vector3(fitSpan*1.8,fitSpan*1.35,fitSpan*1.9);
    camera.position.copy(controls.target).add(offset);camera.zoom=1;camera.far=fitSpan*25;
    camera.lookAt(controls.target);resize(true);controls.update();invalidate();
    host.dataset.viewerFraming=name==='all'?'all_paths':'model';
  }
  let width=0,height=0;
  function resize(force=false) {
    if(disposed)return;
    const w=Math.max(1,host.clientWidth), h=Math.max(1,host.clientHeight);
    if(force||w!==width||h!==height){
      width=w;height=h;
      renderer.setSize(w,h,false);
      const aspect=w/h;
      camera.left=-fitSpan*1.05*aspect;
      camera.right=fitSpan*1.05*aspect;
      camera.top=fitSpan*1.05;
      camera.bottom=-fitSpan*1.05;
      camera.updateProjectionMatrix();
      invalidate();
    }
  }
  function draw(now) {
    frame=0;
    if(disposed||document.hidden||!host.isConnected)return;
    drawing=true;
    controls.update();
    drawing=false;
    const bounded=controls.target.clone().clampLength(0,fitSpan*2);
    camera.position.add(bounded.clone().sub(controls.target));controls.target.copy(bounded);
    host.dataset.viewerCamera=JSON.stringify(snapshot());
    window.dispatchEvent(new CustomEvent('hmi:camera'));
    try{renderer.render(scene,camera);resolveReady(true);}
    catch(error){rejectReady(error);return;}
    host.dataset.viewerFrames=String(++renderFrames);
    host.dataset.viewerDrawCalls=String(renderer.info.render.calls);
    host.dataset.viewerTriangles=String(renderer.info.render.triangles);
    host.dataset.viewerGeometryBytes=String(meshes.reduce((sum,mesh)=>sum+
      Object.values(mesh.geometry.attributes).reduce((n,a)=>n+a.array.byteLength,0)+
      (mesh.geometry.index?.array.byteLength||0)+(mesh.instanceMatrix?.array.byteLength||0),0));
    if(interacting||now<settleUntil)schedule();
  }
  function visibility() {if(!document.hidden)invalidate();}
  function contextLost(event) {event.preventDefault();host.dataset.viewerStatus="context-lost";}
  renderer.domElement.addEventListener("webglcontextlost",contextLost);
  document.addEventListener("visibilitychange",visibility);
  const observer = new ResizeObserver(()=>resize());
  observer.observe(host);
  setView("iso");
  resize();
  function snapshot(){return {position:camera.position.toArray(),target:controls.target.toArray(),zoom:camera.zoom,panLimit:fitSpan*2};}
  return {
    ready,setView,setPresentation,setFeatures,layerFraction,snapshot,
    dispose() {
      if(disposed)return;
      disposed=true;resolveReady(false);
      cancelAnimationFrame(frame);
      observer.disconnect();
      document.removeEventListener("visibilitychange",visibility);
      renderer.domElement.removeEventListener("webglcontextlost",contextLost);
      controls.removeEventListener("change",onControlsChange);
      controls.removeEventListener("start",onControlsStart);
      controls.removeEventListener("end",onControlsEnd);
      for(const type of gestureEvents)renderer.domElement.removeEventListener(type,containGesture);
      delete host.dataset.viewerCamera;
      controls.dispose();
      for(const geometry of new Set([cylinder,...meshes.map(mesh=>mesh.geometry)]))geometry.dispose();
      grid.geometry.dispose();
      grid.material.dispose();
      for(const mesh of meshes){mesh.material.dispose();if(mesh.isInstancedMesh)mesh.dispose();}
      pathGeometry.dispose();paths.material.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
      renderer.domElement.remove();
      delete host.dataset.viewerPipeline;delete host.dataset.viewerDrawCalls;delete host.dataset.viewerTriangles;delete host.dataset.viewerGeometryBytes;delete host.dataset.viewerPixelRatio;delete host.dataset.viewerFraming;
      delete host.dataset.viewerFrames;
      delete host.dataset.viewerStatus;delete host.dataset.viewerPresentation;delete host.dataset.viewerRange;
      delete host.dataset.viewerLayer;
    }
  };
}
