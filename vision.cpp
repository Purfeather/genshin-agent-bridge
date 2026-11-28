// SPDX-License-Identifier: GPL-3.0-or-later
// BetterGI template/ROI semantics, limited to dialogue, explicit exit and world HUD.
// No OCR, no game process access, no input. Windows WIC + normalized correlation.
#define NOMINMAX
#include <windows.h>
#include <wincodec.h>
#include <wrl/client.h>
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <iostream>
#include <vector>
using Microsoft::WRL::ComPtr;
namespace fs = std::filesystem;
void ok(HRESULT hr) { if (FAILED(hr)) throw std::runtime_error("image_decode_failed"); }
struct Image { int w,h; std::vector<float> p; };
void saveGray(Image const& im,fs::path path,int x,int y,int w,int h){
    if(x<0||y<0||w<1||h<1||x+w>im.w||y+h>im.h)throw std::runtime_error("crop_invalid");
    ComPtr<IWICImagingFactory> f;ok(CoCreateInstance(CLSID_WICImagingFactory,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&f)));
    ComPtr<IWICStream>s;ok(f->CreateStream(&s));ok(s->InitializeFromFilename(path.c_str(),GENERIC_WRITE));
    ComPtr<IWICBitmapEncoder>e;ok(f->CreateEncoder(GUID_ContainerFormatPng,nullptr,&e));ok(e->Initialize(s.Get(),WICBitmapEncoderNoCache));
    ComPtr<IWICBitmapFrameEncode>b;ok(e->CreateNewFrame(&b,nullptr));ok(b->Initialize(nullptr));ok(b->SetSize(w,h));
    auto format=GUID_WICPixelFormat8bppGray;ok(b->SetPixelFormat(&format));std::vector<BYTE>p(size_t(w)*h);
    for(int j=0;j<h;++j)for(int i=0;i<w;++i)p[size_t(j)*w+i]=BYTE(std::round(im.p[size_t(y+j)*im.w+x+i]));
    ok(b->WritePixels(h,w,UINT(p.size()),p.data()));ok(b->Commit());ok(e->Commit());
}
Image load(fs::path path, int w=0, int h=0, bool gold=false) {
    ComPtr<IWICImagingFactory> factory; ok(CoCreateInstance(CLSID_WICImagingFactory,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&factory)));
    ComPtr<IWICBitmapDecoder> decoder; ok(factory->CreateDecoderFromFilename(path.c_str(),nullptr,GENERIC_READ,WICDecodeMetadataCacheOnDemand,&decoder));
    ComPtr<IWICBitmapFrameDecode> frame; ok(decoder->GetFrame(0,&frame));
    UINT iw,ih; ok(frame->GetSize(&iw,&ih));
    if (iw==0 || ih==0 || uint64_t(iw)*ih>40000000) throw std::runtime_error("image_size_invalid");
    if (!w) {w=iw;h=ih;}
    ComPtr<IWICBitmapSource> source=frame;
    ComPtr<IWICBitmapScaler> scaler;
    if (int(iw)!=w || int(ih)!=h) {ok(factory->CreateBitmapScaler(&scaler));ok(scaler->Initialize(source.Get(),w,h,WICBitmapInterpolationModeFant));source=scaler;}
    ComPtr<IWICFormatConverter> cv; ok(factory->CreateFormatConverter(&cv));
    ok(cv->Initialize(source.Get(),GUID_WICPixelFormat32bppBGRA,WICBitmapDitherTypeNone,nullptr,0,WICBitmapPaletteTypeCustom));
    std::vector<BYTE> bytes(size_t(w)*h*4);ok(cv->CopyPixels(nullptr,w*4,UINT(bytes.size()),bytes.data()));
    Image out{w,h,std::vector<float>(size_t(w)*h)};
    for(size_t i=0;i<out.p.size();++i){
        if(gold){
            // Speaker identity comes from gold glyphs, not the scenery behind the label.
            float b=bytes[i*4],g=bytes[i*4+1],r=bytes[i*4+2];
            out.p[i]=255*std::clamp((std::min)((r-b-60)/140.f,(g-b-40)/120.f),0.f,1.f);
        }else out.p[i]=(bytes[i*4]*29+bytes[i*4+1]*150+bytes[i*4+2]*77)/256.f;
    }
    if(gold){
        // One-pixel Gaussian smoothing tolerates 1080p vs downsampled-4K glyph rasterization.
        auto ink=out.p;
        for(int y=1;y<h-1;++y)for(int x=1;x<w-1;++x){
            size_t i=size_t(y)*w+x;
            out.p[i]=(ink[i-w-1]+2*ink[i-w]+ink[i-w+1]+2*ink[i-1]+4*ink[i]+2*ink[i+1]+ink[i+w-1]+2*ink[i+w]+ink[i+w+1])/16.f;
        }
    }
    return out;
}
struct Match {double score;int x,y;};
struct Box {int x,y,w,h;};
std::vector<Match> match(Image const& im,Image const& t,Box b) {
    b.x=(std::max)(0,b.x);b.y=(std::max)(0,b.y);
    b.w=(std::min)(im.w-b.x,b.w);b.h=(std::min)(im.h-b.y,b.h);
    double mean=0,energy=0;for(auto v:t.p)mean+=v;mean/=t.p.size();
    std::vector<float> centered;for(auto v:t.p){centered.push_back(float(v-mean));energy+=(v-mean)*(v-mean);}
    if(energy<1)throw std::runtime_error("constant_template");
    // Integral images make local mean/variance exact and independent of background brightness.
    std::vector<double> sum(size_t(im.w+1)*(im.h+1)),sq(sum.size());int pitch=im.w+1;
    for(int y=0;y<im.h;++y){double a=0,c=0;for(int x=0;x<im.w;++x){float v=im.p[size_t(y)*im.w+x];a+=v;c+=v*v;
        sum[size_t(y+1)*pitch+x+1]=sum[size_t(y)*pitch+x+1]+a;sq[size_t(y+1)*pitch+x+1]=sq[size_t(y)*pitch+x+1]+c;}}
    auto rect=[&](std::vector<double> const& v,int x,int y){return v[size_t(y+t.h)*pitch+x+t.w]-v[size_t(y)*pitch+x+t.w]-v[size_t(y+t.h)*pitch+x]+v[size_t(y)*pitch+x];};
    auto score=[&](int x,int y){double s=rect(sum,x,y),e=rect(sq,x,y)-s*s/t.p.size();if(e<1)return -1.;
        // Conservative prefilter; full NCC below remains the acceptance score.
        double a=0,b=0,aa=0,bb=0,ab=0,n=0;
        for(int ty=1;ty<t.h;ty+=3)for(int tx=1;tx<t.w;tx+=3){double v=im.p[size_t(y+ty)*im.w+x+tx],u=t.p[size_t(ty)*t.w+tx];
            a+=v;b+=u;aa+=v*v;bb+=u*u;ab+=v*u;++n;}
        double denominator=(aa-a*a/n)*(bb-b*b/n);
        if(denominator>1 && (ab-a*b/n)/std::sqrt(denominator)<.55)return -1.;
        double dot=0;for(int ty=0;ty<t.h;++ty){auto* p=&im.p[size_t(y+ty)*im.w+x];auto* q=&centered[size_t(ty)*t.w];
            for(int tx=0;tx<t.w;++tx)dot+=p[tx]*q[tx];}return dot/std::sqrt(e*energy);};
    // Exhaustive search; tiny, fixed ROIs and an external process deadline bound its cost.
    std::vector<Match> peaks;
    for(int y=b.y;y<=b.y+b.h-t.h;++y)for(int x=b.x;x<=b.x+b.w-t.w;++x){double v=score(x,y);
        if(v>=.74)peaks.push_back({v,x,y});}
    std::sort(peaks.begin(),peaks.end(),[](auto a,auto c){return a.score>c.score;});
    std::vector<Match> unique;
    for(auto m:peaks){bool overlap=false;for(auto u:unique)if(abs(m.x-u.x)<t.w && abs(m.y-u.y)<t.h)overlap=true;
        if(!overlap){unique.push_back(m);if(unique.size()==4)break;}}
    return unique;
}
int wmain(int argc,wchar_t**argv){
    try{
        ok(CoInitializeEx(nullptr,COINIT_MULTITHREADED));
        if(argc==8&&(std::wstring(argv[1])==L"--crop"||std::wstring(argv[1])==L"--crop-gold")){
            auto im=load(argv[2],1920,1080,std::wstring(argv[1])==L"--crop-gold");saveGray(im,argv[7],_wtoi(argv[3]),_wtoi(argv[4]),_wtoi(argv[5]),_wtoi(argv[6]));return 0;}
        if(argc!=3)throw std::runtime_error("usage_image_assets");
        auto raw=load(argv[1]);
        if(std::abs(double(raw.w)/raw.h-16./9.)>.01)throw std::runtime_error("unsupported_aspect_ratio");
        auto im=load(argv[1],1920,1080);fs::path assets=argv[2];
        auto gold=load(argv[1],1920,1080,true);
        struct Spec{char const* name;wchar_t const* file;Box roi;double threshold;};
        // 固定模板与固定搜索区域；命中风险图标只用于阻止动作，不用于选择或确认。
        Spec specs[]={
            {"talk",L"disabled_ui.png",{0,0,640,135},.86},
            {"main",L"paimon_menu.png",{0,0,480,270},.86},
            {"option",L"icon_option.png",{960,90,640,980},.86},
            {"exit",L"chat_exit.png",{1182,378,345,509},.88},
            {"quest",L"icon_exclamation.png",{960,90,640,980},.90},
            {"reward",L"icon_daily_reward.png",{960,90,640,980},.90},
            {"expedition",L"icon_explore.png",{960,90,640,980},.90},
            {"submit",L"submit_goods.png",{0,0,960,360},.98},
            {"exit_text",L"donna_farewell.png",{1182,378,400,540},.94},
            {"speaker",L"donna_name_gold.png",{850,820,220,90},.94},
            {"modal_star",L"prompt_dialog_left_bottom_star.png",{0,540,960,540},.88},
            {"modal_white",L"btn_white_confirm.png",{400,420,1120,620},.92},
            {"modal_black",L"btn_black_confirm.png",{400,420,1120,620},.92},
            {"modal_recover",L"btn_white_recover.png",{580,950,90,95},.92},
            {"modal_revive",L"revive_confirm.png",{960,540,960,540},.90}};
        std::cout<<"{\"status\":\"success\",\"width\":"<<raw.w<<",\"height\":"<<raw.h<<",\"matches\":{";
        for(int i=0;i<int(std::size(specs));++i){auto s=specs[i];auto templ=load(assets/s.file);auto found=match(std::string(s.name)=="speaker"?gold:im,templ,s.roi);
            if(i)std::cout<<",";std::cout<<"\""<<s.name<<"\":{\"threshold\":"<<s.threshold<<",\"hits\":[";
            int count=0;for(auto m:found){if(m.score<s.threshold)continue;if(count++)std::cout<<",";
                std::cout<<"{\"score\":"<<m.score<<",\"x\":"<<int(std::round((m.x+templ.w/2.)*raw.w/1920.))
                    <<",\"y\":"<<int(std::round((m.y+templ.h/2.)*raw.h/1080.))<<"}";}
            std::cout<<"],\"best\":"<<(found.empty()?0:found[0].score)<<"}";}
        std::cout<<"}}";return 0;
    }catch(std::exception const&e){std::cout<<"{\"status\":\"error\",\"error\":\""<<e.what()<<"\"}";return 1;}
}
