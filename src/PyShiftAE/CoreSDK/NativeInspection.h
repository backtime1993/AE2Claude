// Helpers private to NativeAutomation.cpp. No AE handles outlive dispatch().
#pragma once

struct InspectionPixels {
    int width=0, height=0, fullWidth=0, fullHeight=0;
    std::string matchName, rgba;
};

// AE worlds are ARGB and rows can contain padding. Preserve native samples,
// including super-white and negative floats, using interleaved RGBA on the wire.
template<class Pixel>
void copyRegion(InspectionPixels& out, const Pixel* pixels, A_u_long stride,
                int left, int top) {
    if (!pixels || stride < size_t(out.fullWidth)*sizeof(Pixel))
        throw std::runtime_error("invalid_pixel_world");
    using T = decltype(pixels[0].red);
    const size_t bytes = size_t(out.width)*out.height*4*sizeof(T);
    if (bytes > 32u*1024*1024) throw std::invalid_argument("region_exceeds_32MiB");
    out.rgba.resize(bytes);
    auto dest=out.rgba.data();
    for (int y=0;y<out.height;++y) {
        const Pixel* row=reinterpret_cast<const Pixel*>(
            reinterpret_cast<const char*>(pixels)+size_t(y+top)*stride)+left;
        for (int x=0;x<out.width;++x) {
            T rgba[4]={row[x].red,row[x].green,row[x].blue,row[x].alpha};
            std::memcpy(dest,rgba,sizeof(rgba));
            dest+=sizeof(rgba);
        }
    }
}

InspectionPixels inspectPixels(int compID,int layerID,int index,const std::string& stage,
                               double t,int depth,const std::vector<int>& roi,int factor) {
    if (compID<=0 || layerID<0 || index< -1 || index>4095 ||
        (index>=0 && (!layerID || (stage!="before" && stage!="after"))) ||
        (index<0 && stage!="output") || (depth!=8 && depth!=16 && depth!=32) ||
        factor<1 || factor>16 || (!roi.empty() && (factor!=1 || roi.size()!=4 ||
        roi[0]<0 || roi[1]<0 || roi[0]>=roi[2] || roi[1]>=roi[3])))
        throw std::invalid_argument("invalid_pixel_request");
    Sdk sdk;
    auto comp=composition(sdk,compID);
    AEGP_ItemH item=nullptr;
    check(sdk.comps->AEGP_GetItemFromComp(comp,&item),"composition");
    A_Time duration{};
    check(sdk.items->AEGP_GetItemDuration(item,&duration),"duration");
    if (!std::isfinite(t) || t<0 || t>=seconds(duration))
        throw std::invalid_argument("time_outside_comp");
    const auto when=nativeTime(t);
    const auto worldType=depth==32 ? AEGP_WorldType_32 :
                         depth==16 ? AEGP_WorldType_16 : AEGP_WorldType_8;
    auto layers=sdk.suites.LayerRenderOptionsSuite2();
    auto render=sdk.suites.RenderSuite5();
    auto effects=sdk.suites.EffectSuite4();
    struct Effect {
        AEGP_EffectSuite4* suite;
        AEGP_EffectRefH ref=nullptr;
        ~Effect(){if(ref)suite->AEGP_DisposeEffect(ref);}
    } effect{effects};
    struct LayerOptions {
        AEGP_LayerRenderOptionsSuite2* suite;
        AEGP_LayerRenderOptionsH ref=nullptr;
        ~LayerOptions(){if(ref)suite->AEGP_Dispose(ref);}
    } opts{layers};
    RenderOptions options{sdk};
    FrameReceipt receipt{sdk};
    InspectionPixels out;
    A_long cw=0,ch=0;
    check(sdk.items->AEGP_GetItemDimensions(item,&cw,&ch),"dimensions");
    if(layerID) {
        auto layer=findLayer(sdk,comp,layerID);
        AEGP_ObjectType type{};
        check(sdk.layers->AEGP_GetLayerObjectType(layer,&type),"layer_type");
        if(type==AEGP_ObjectType_LIGHT || type==AEGP_ObjectType_CAMERA)
            throw std::invalid_argument("non_image_layer");
        if(index<0) {
            check(layers->AEGP_NewFromLayer(sdk.plugin,layer,&opts.ref),"layer_options");
        } else {
            A_long count=0;
            check(effects->AEGP_GetLayerNumEffects(layer,&count),"effect_count");
            if(index>=count)throw std::invalid_argument("effect_index_out_of_range");
            check(effects->AEGP_GetLayerEffectByIndex(sdk.plugin,layer,index,&effect.ref),"effect_lookup");
            if(!effect.ref)throw std::runtime_error("missing_effect");
            AEGP_InstalledEffectKey key{};
            check(effects->AEGP_GetInstalledKeyFromLayerEffect(effect.ref,&key),"installed_effect");
            A_char match[AEGP_MAX_EFFECT_MATCH_NAME_SIZE]{};
            check(effects->AEGP_GetEffectMatchName(key,match),"effect_match");
            out.matchName=match;
            if(stage=="before")
                check(layers->AEGP_NewFromUpstreamOfEffect(sdk.plugin,effect.ref,&opts.ref),"upstream");
            else
                check(layers->AEGP_NewFromDownstreamOfEffect(sdk.plugin,effect.ref,&opts.ref),"downstream");
        }
        check(layers->AEGP_SetWorldType(opts.ref,worldType),"layer_depth");
        check(layers->AEGP_SetMatteMode(opts.ref,AEGP_MatteMode_STRAIGHT),"straight_alpha");
        check(layers->AEGP_SetTime(opts.ref,when),"layer_time");
        check(layers->AEGP_SetDownsampleFactor(opts.ref,factor,factor),"layer_scale");
        check(render->AEGP_RenderAndCheckoutLayerFrame(opts.ref,nullptr,nullptr,&receipt.handle),"effect_render");
    } else {
        auto compOpts=sdk.suites.RenderOptionsSuite2();
        check(compOpts->AEGP_NewFromItem(sdk.plugin,item,&options.comp),"comp_options");
        check(compOpts->AEGP_SetWorldType(options.comp,worldType),"comp_depth");
        check(compOpts->AEGP_SetMatteMode(options.comp,AEGP_MatteMode_STRAIGHT),"straight_alpha");
        check(compOpts->AEGP_SetTime(options.comp,when),"comp_time");
        check(compOpts->AEGP_SetDownsampleFactor(options.comp,factor,factor),"comp_scale");
        if(!roi.empty()){
            if(roi[2]>cw || roi[3]>ch)throw std::invalid_argument("roi_outside_comp");
            A_LRect rect{};rect.left=roi[0];rect.top=roi[1];rect.right=roi[2];rect.bottom=roi[3];
            check(compOpts->AEGP_SetRegionOfInterest(options.comp,&rect),"comp_roi");
        }
        check(render->AEGP_RenderAndCheckoutFrame(options.comp,nullptr,nullptr,&receipt.handle),"pixel_render");
    }
    AEGP_WorldH world=nullptr;
    check(render->AEGP_GetReceiptWorld(receipt.handle,&world),"pixel_world");
    auto worlds=sdk.suites.WorldSuite3();
    A_long w=0,h=0;
    A_u_long stride=0;
    AEGP_WorldType actual{};
    check(worlds->AEGP_GetSize(world,&w,&h),"size");
    resolveCachedRegion(sdk,options.comp,receipt,world,w,h,cw,ch,roi);
    check(worlds->AEGP_GetType(world,&actual),"world_type");
    if(actual!=worldType || w<1 || h<1 || w>1000000 || h>1000000)
        throw std::runtime_error("unexpected_world_type_or_size");
    check(worlds->AEGP_GetRowBytes(world,&stride),"stride");
    out.fullWidth=out.width=w;out.fullHeight=out.height=h;
    int x=0,y=0;
    if(!roi.empty()){
        out.width=roi[2]-roi[0];out.height=roi[3]-roi[1];
        if(layerID || (w==cw && h==ch)){
            if(roi[2]>w || roi[3]>h)throw std::invalid_argument("roi_outside_world");
            x=roi[0];y=roi[1];
        } else if(w!=out.width || h!=out.height)throw std::runtime_error("unexpected_roi_world");
    }
    if(depth==32) {
        PF_PixelFloat* p=nullptr;
        check(worlds->AEGP_GetBaseAddr32(world,&p),"float_pixels");
        copyRegion(out,p,stride,x,y);
    } else if(depth==16) {
        PF_Pixel16* p=nullptr;
        check(worlds->AEGP_GetBaseAddr16(world,&p),"deep_pixels");
        copyRegion(out,p,stride,x,y);
    } else {
        PF_Pixel8* p=nullptr;
        check(worlds->AEGP_GetBaseAddr8(world,&p),"byte_pixels");
        copyRegion(out,p,stride,x,y);
    }
    return out;
}

std::vector<float> renderPCM(int id,double start,double duration) {
    if(start<0 || !std::isfinite(start) || !std::isfinite(duration) || duration<=0 || duration>120)
        throw std::invalid_argument("invalid_audio_range");
    Sdk sdk;
    auto c=composition(sdk,id);
    AEGP_ItemH item=nullptr;
    check(sdk.comps->AEGP_GetItemFromComp(c,&item),"comp_item");
    A_Time end{};
    check(sdk.items->AEGP_GetItemDuration(item,&end),"duration");
    if(start+duration>seconds(end)+.00001)throw std::invalid_argument("audio_range_outside_comp");
    auto t=nativeTime(start),d=nativeTime(duration);
    auto suite=sdk.suites.SoundDataSuite1();
    struct Sound {
        AEGP_SoundDataSuite1* s;
        AEGP_SoundDataH h=nullptr;
        bool locked=false;
        ~Sound(){
            if(locked)s->AEGP_UnlockSoundDataSamples(h);
            if(h)s->AEGP_DisposeSoundData(h);
        }
    } sound{suite};
    AEGP_SoundDataFormat format{22050,AEGP_SoundEncoding_FLOAT,4,1};
    check(sdk.suites.RenderSuite5()->AEGP_RenderNewItemSoundData(item,&t,&d,&format,nullptr,nullptr,&sound.h),"render_audio");
    if(!sound.h)return {};
    A_long n=0;
    void* ptr=nullptr;
    check(suite->AEGP_GetNumSamples(sound.h,&n),"sample_count");
    check(suite->AEGP_GetSoundDataFormat(sound.h,&format),"sample_format");
    if(format.encoding!=AEGP_SoundEncoding_FLOAT || format.num_channelsL!=1 ||
       format.bytes_per_sampleL!=4 || format.sample_rateF!=22050 || n<0 || n>2650000)
        throw std::runtime_error("unexpected_pcm_format");
    if(!n)return {};
    check(suite->AEGP_LockSoundDataSamples(sound.h,&ptr),"pcm_lock");sound.locked=true;
    if(!ptr)throw std::runtime_error("missing_pcm");
    auto pcm=static_cast<const float*>(ptr);
    return std::vector<float>(pcm,pcm+n);
}

struct ChangeSet {
    std::array<unsigned char,4> stamp{};
    std::vector<bool> changed;
};

ChangeSet readChanges(int id,const std::vector<std::array<double,2>>& ranges,
                      const std::vector<unsigned char>& baseline) {
    if(id<=0 || ranges.empty() || ranges.size()>512 || (!baseline.empty() && baseline.size()!=4))
        throw std::invalid_argument("invalid_change_request");
    Sdk sdk;
    auto comp=composition(sdk,id);
    AEGP_ItemH item=nullptr;
    check(sdk.comps->AEGP_GetItemFromComp(comp,&item),"comp_item");
    A_Time end{};
    check(sdk.items->AEGP_GetItemDuration(item,&end),"duration");
    auto render=sdk.suites.RenderSuite5();
    AEGP_TimeStamp now{},then{};
    static_assert(sizeof(now)==4,"Unexpected AE rendering timestamp size");
    check(render->AEGP_GetCurrentTimestamp(&now),"video_timestamp");
    ChangeSet out;
    std::memcpy(out.stamp.data(),&now,sizeof(now));
    if(!baseline.empty())std::memcpy(&then,baseline.data(),sizeof(then));
    for(auto& r:ranges){
        if(!std::isfinite(r[0]+r[1]) || r[0]<0 || r[1]<=0 || r[0]+r[1]>seconds(end)+.00001)
            throw std::invalid_argument("range_outside_comp");
        auto start=nativeTime(r[0]),len=nativeTime(r[1]);
        A_Boolean changed=TRUE;
        if(!baseline.empty())
            check(render->AEGP_HasItemChangedSinceTimestamp(item,&start,&len,&then,&changed),"video_changed");
        out.changed.push_back(changed!=0);
    }
    return out;
}
