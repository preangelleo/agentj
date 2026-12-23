// The RGB bytes of a browser screenshot (8-bit, non-interlaced RGB / RGBA), so a pixel test needs no ImageMagick on the machine.
import {inflateSync} from 'node:zlib';
export function pngRgb(png){
 const u32=(at)=>png.readUInt32BE(at),width=u32(16),height=u32(20),type=png[25],bpp={2:3,6:4}[type];
 if(png[24]!==8||!bpp||png[28])throw new Error('unsupported PNG: depth '+png[24]+' type '+type);
 const parts=[];for(let at=8;at<png.length;at+=12+u32(at))if(png.toString('latin1',at+4,at+8)==='IDAT')parts.push(png.subarray(at+8,at+8+u32(at)));
 const raw=inflateSync(Buffer.concat(parts)),stride=width*bpp,rgb=Buffer.alloc(width*height*3);let prev=Buffer.alloc(stride);
 for(let y=0,at=0;y<height;y++,at+=stride+1){
  const filter=raw[at],line=Buffer.from(raw.subarray(at+1,at+1+stride));
  for(let x=0;x<stride;x++){
   const a=x<bpp?0:line[x-bpp],b=prev[x],c=x<bpp?0:prev[x-bpp];let add=0;
   if(filter===1)add=a;else if(filter===2)add=b;else if(filter===3)add=(a+b)>>1;
   else if(filter===4){const p=a+b-c,pa=Math.abs(p-a),pb=Math.abs(p-b),pc=Math.abs(p-c);add=pa<=pb&&pa<=pc?a:pb<=pc?b:c;}
   line[x]+=add;
  }
  for(let x=0;x<width;x++)line.copy(rgb,(y*width+x)*3,x*bpp,x*bpp+3);
  prev=line;
 }
 return {width,height,rgb};
}
