#include <math.h>
#include <stdlib.h>
// explicit enthalpy finite volumes on a graph. mat 0 metal, 1 sand. tables uniform in H: T, theta (Kirchhoff), and k(T) uniform in T.
typedef struct {double h0,dh; const double*T; const double*Q; int n;} Tab;
long run(long n,long m,const int*mat,const double*vol,double*H,const int*I,const int*J,const double*A,const double*di,const double*dj,const double*R,
 const double*h0,const double*dh,const double*T0,const double*Th0,const double*T1,const double*Th1,int nt,double k0,double dk,const double*km,const double*ks,int nk,double hs,double dt,long maxstep,double*tsol,long nmetal){
 double*T=malloc(n*8),*Q=malloc(n*8),*net=calloc(n,8);long left=nmetal,s;
 for(s=0;s<maxstep&&left;s++){
  for(long c=0;c<n;c++){int b=mat[c];double x=(H[c]-h0[b])/dh[b];int i=(int)x;if(i<0)i=0;if(i>nt-2)i=nt-2;x-=i;const double*t=b?T1:T0,*q=b?Th1:Th0;T[c]=t[i]+x*(t[i+1]-t[i]);Q[c]=q[i]+x*(q[i+1]-q[i]);net[c]=0;}
  for(long l=0;l<m;l++){int a=I[l],b=J[l];double q;
   if(mat[a]==mat[b]) q=A[l]*(Q[b]-Q[a])/(di[l]+dj[l]);
   else {double kk[2];int cc[2]={a,b};for(int e=0;e<2;e++){double x=(T[cc[e]]-k0)/dk;int i=(int)x;if(i<0)i=0;if(i>nk-2)i=nk-2;x-=i;const double*k=mat[cc[e]]?ks:km;kk[e]=k[i]+x*(k[i+1]-k[i]);}
     q=A[l]*(T[b]-T[a])/(di[l]/kk[0]+R[l]+dj[l]/kk[1]);}
   net[a]+=q;net[b]-=q;}
  for(long c=0;c<n;c++){double o=H[c];H[c]=o+dt*net[c]/vol[c];
   if(!mat[c]&&tsol[c]<0&&H[c]<=hs){tsol[c]=(s+(o-hs)/(o-H[c]))*dt;left--;}}
 }
 free(T);free(Q);free(net);return left?-1:s;}
