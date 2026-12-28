import file from './rig.json'
type Role=(typeof file.roles)['gemini']
export type PoseFrame=keyof Role['poses']
export const rig=file
export function rigFor(face:string):Role|undefined{
 return Object.hasOwn(file.roles,face)?file.roles[face as keyof typeof file.roles]:undefined
}
// Design coordinates are local to the 182 x 198 actor button. Every cropped
// image is registered by its own floor contact, including the wheelchair.
export function registration(face:string,job:PoseFrame,right:boolean){
 const role=rigFor(face)
 if(!role)return
 const {pin,pivot,size,flip,collar}=role.poses[job]
 // Preserve the drawing's aspect ratio while keeping shoulder height consistent.
 const ratio=role.neckDrop/(pivot[1]-collar[1])
 const mirrored=job!=='review'&&right!==flip
 const axis=pivot[0]*ratio
 const left=91-axis,top=198-file.scene.baseline-pivot[1]*ratio
 return {mirrored,axis,left,top,width:size[0]*ratio,height:size[1]*ratio,
  neckX:91+(mirrored?-1:1)*(collar[0]-pivot[0])*ratio,neckY:top+collar[1]*ratio,
  pinX:91+(mirrored?-1:1)*(pin[0]-pivot[0])*ratio,
  pinY:top+pin[1]*ratio}
}