// Orthographic section of the three levels in the recovery plan.
(() => {
  const canvas = document.querySelector('#pyramid');
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const width = 480, height = 264;
  const layers = [
    { name: 'INTENT', note: 'Safe operation', low: 106, high: 160, lift: 32, labelY: 44 },
    { name: 'OUTCOME', note: 'Validated execution', low: 55, high: 106, lift: 16, labelY: 113 },
    { name: 'WORK', low: 0, high: 55, lift: 0, labelY: 185 }
  ];
  const inks = {
    paper: {line:'#4f6683', left:'#e3ebf5', right:'#c8d7ea', top:'#f2f6fc'},
    pending: {line:'#164da4', left:'#8bb8ff', right:'#5c96ea', top:'#b4d2ff'},
    pass: {line:'#086453', left:'#8cd4c2', right:'#5cb8a2', top:'#b6e8d9'},
    fail: {line:'#973e24', left:'#f5b298', right:'#e38c72', top:'#ffd3c1'}
  };
  let observation = 'pending', node = 'TASK-201';

  function project(x,z,h) {
    return [174 + .89*x - .68*z, 178 + .32*x + .40*z - h*.84];
  }
  function square(radius,h) {
    return [[-radius,-radius],[radius,-radius],[radius,radius],[-radius,radius]].map(([x,z])=>project(x,z,h));
  }
  function line(points, stroke, weight = 1, fill) {
    ctx.beginPath();
    points.forEach(([x,y],i)=>i ? ctx.lineTo(x,y) : ctx.moveTo(x,y));
    if (fill) {ctx.closePath();ctx.fillStyle=fill;ctx.fill();}
    ctx.lineWidth=weight;ctx.strokeStyle=stroke;ctx.stroke();
  }
  function between(a,b,t) {
    return [a[0]+(b[0]-a[0])*t,a[1]+(b[1]-a[1])*t];
  }
  function face(a,b,c,d,palette,fill) {
    line([a,b,c,d],palette.line,1.25,fill);
    for (let i=1;i<6;i++) {
      line([between(a,b,i/6),between(d,c,i/6)],palette.line+'76',.65);
    }
    for (let i=1;i<3;i++) {
      line([between(a,d,i/3),between(b,c,i/3)],palette.line+'76',.65);
    }
  }
  function draw() {
    const box=canvas.getBoundingClientRect();
    if (!box.width || !box.height) return;
    const density=Math.min(window.devicePixelRatio || 1,3);
    canvas.width=Math.round(box.width*density);
    canvas.height=Math.round(box.height*density);
    const scale=Math.min(canvas.width/width,canvas.height/height);
    ctx.setTransform(scale,0,0,scale,(canvas.width-width*scale)/2,(canvas.height-height*scale)/2);
    ctx.setLineDash([3,4]);
    line([[174,7],[174,255]],'#8c9cb3',.85);
    const footprint=square(102,-2);
    line([...footprint,footprint[0]],'#92a4bf',.85);
    ctx.setLineDash([]);
    for (const layer of [...layers].reverse()) {
      const isWork=layer.name==='WORK';
      const palette=(isWork || node==='PLAN-001') ? inks[observation] : inks.paper;
      const radius=h=>94*(1-h/160);
      const base=square(radius(layer.low),layer.low+layer.lift);
      const top=square(radius(layer.high),layer.high+layer.lift);
      face(base[3],base[2],top[2],top[3],palette,palette.left);
      face(base[2],base[1],top[1],top[2],palette,palette.right);
      if (layer.high<160) face(top[0],top[1],top[2],top[3],palette,palette.top);
      const anchor=between(base[1],top[1],.44);
      const y=layer.labelY;
      line([anchor,[anchor[0]+16,anchor[1]],[332,y],[347,y]],palette.line,.9);
      ctx.fillStyle=palette.line;
      ctx.fillRect(anchor[0]-2,anchor[1]-2,4,4);
      ctx.textBaseline='middle';
      const compact=box.width<440;
      ctx.font=compact ? 'bold 19px Menlo, monospace' : 'bold 14px Menlo, monospace';
      ctx.fillText(layer.name,353,y);
      if (!compact) {
        ctx.font='12px Menlo, monospace';
        ctx.fillStyle='#43546c';
        ctx.fillText(isWork ? (node==='PLAN-001' ? 'Plan review' : node) : layer.note,353,y+17);
      }
    }
  }
  document.addEventListener('pyramid:route', event=>{
    ({observation,node}=event.detail);
    draw();
  });
  new ResizeObserver(draw).observe(canvas);
  draw();
})();
