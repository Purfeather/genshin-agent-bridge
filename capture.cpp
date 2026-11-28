// SPDX-License-Identifier: GPL-3.0-or-later
// Native port of BetterGI Fischless.GameCapture GraphicsCapture + helpers.
// See PROVENANCE.json and LICENSE. New session per call; never returns _latestFrame.
#define NOMINMAX
#include <windows.h>
#include <d3d11.h>
#include <dxgi.h>
#include <dwmapi.h>
#include <wincodec.h>
#include <windows.graphics.capture.interop.h>
#include <windows.graphics.directx.direct3d11.interop.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <winrt/Windows.Graphics.DirectX.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>
#include <iostream>
#include <vector>
#include <chrono>
using namespace winrt;
using namespace winrt::Windows::Graphics::Capture;
using namespace winrt::Windows::Graphics::DirectX;
using namespace winrt::Windows::Graphics::DirectX::Direct3D11;

struct Geometry { RECT bounds, client; POINT origin; UINT dpi; };
Geometry geometry(HWND hwnd) {
    Geometry g{};
    if (!IsWindow(hwnd) || IsIconic(hwnd)) throw std::runtime_error("window_unavailable");
    check_hresult(DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, &g.bounds, sizeof(RECT)));
    if (!GetClientRect(hwnd, &g.client) || !ClientToScreen(hwnd, &g.origin)) throw std::runtime_error("geometry_failed");
    g.dpi = GetDpiForWindow(hwnd);
    return g;
}
bool same(Geometry const& a, Geometry const& b) {
    return EqualRect(&a.bounds, &b.bounds) && EqualRect(&a.client, &b.client)
        && a.origin.x == b.origin.x && a.origin.y == b.origin.y && a.dpi == b.dpi;
}
void png(wchar_t const* path, BYTE* data, UINT width, UINT height) {
    auto factory = create_instance<IWICImagingFactory>(CLSID_WICImagingFactory);
    com_ptr<IWICStream> stream;
    check_hresult(factory->CreateStream(stream.put()));
    check_hresult(stream->InitializeFromFilename(path, GENERIC_WRITE));
    com_ptr<IWICBitmapEncoder> encoder;
    check_hresult(factory->CreateEncoder(GUID_ContainerFormatPng, nullptr, encoder.put()));
    check_hresult(encoder->Initialize(stream.get(), WICBitmapEncoderNoCache));
    com_ptr<IWICBitmapFrameEncode> frame;
    check_hresult(encoder->CreateNewFrame(frame.put(), nullptr));
    check_hresult(frame->Initialize(nullptr));
    check_hresult(frame->SetSize(width, height));
    WICPixelFormatGUID format = GUID_WICPixelFormat32bppBGRA;
    check_hresult(frame->SetPixelFormat(&format));
    if (format != GUID_WICPixelFormat32bppBGRA) throw std::runtime_error("png_format_changed");
    check_hresult(frame->WritePixels(height, width * 4, width * height * 4, data));
    check_hresult(frame->Commit()); check_hresult(encoder->Commit());
}
int wmain(int argc, wchar_t** argv) {
    try {
        if (argc != 5) throw std::runtime_error("usage_hwnd_output_timeout_event");
        SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        init_apartment(apartment_type::multi_threaded);
        HWND hwnd = reinterpret_cast<HWND>(_wcstoui64(argv[1], nullptr, 0));
        DWORD budget = wcstoul(argv[3], nullptr, 10);
        if (!budget || budget > 10000) throw std::runtime_error("invalid_timeout");
        HANDLE cancel = OpenEventW(SYNCHRONIZE, FALSE, argv[4]);
        auto begin = std::chrono::steady_clock::now();
        auto check = [&] {
            if (cancel && WaitForSingleObject(cancel, 0) == WAIT_OBJECT_0) throw std::runtime_error("cancelled");
            if (std::chrono::steady_clock::now() - begin >= std::chrono::milliseconds(budget)) throw std::runtime_error("timeout");
        };
        auto g = geometry(hwnd);
        if (!GraphicsCaptureSession::IsSupported()) throw std::runtime_error("wgc_unsupported");
        auto interop = get_activation_factory<GraphicsCaptureItem, IGraphicsCaptureItemInterop>();
        GraphicsCaptureItem item{nullptr};
        check_hresult(interop->CreateForWindow(hwnd, guid_of<GraphicsCaptureItem>(), put_abi(item)));
        com_ptr<ID3D11Device> device;
        com_ptr<ID3D11DeviceContext> context;
        check_hresult(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            nullptr, 0, D3D11_SDK_VERSION, device.put(), nullptr, context.put()));
        com_ptr<IInspectable> inspectable;
        check_hresult(CreateDirect3D11DeviceFromDXGIDevice(device.as<IDXGIDevice>().get(), inspectable.put()));
        auto pool = Direct3D11CaptureFramePool::CreateFreeThreaded(inspectable.as<IDirect3DDevice>(),
            DirectXPixelFormat::B8G8R8A8UIntNormalized, 2, item.Size());
        auto session = pool.CreateCaptureSession(item);
        session.IsCursorCaptureEnabled(false);
        // Keep the OS capture border/consent behavior. No registry or protection changes.
        LARGE_INTEGER started, frequency;
        QueryPerformanceFrequency(&frequency); QueryPerformanceCounter(&started);
        long long start100ns = (started.QuadPart / frequency.QuadPart) * 10000000LL
            + (started.QuadPart % frequency.QuadPart) * 10000000LL / frequency.QuadPart;
        // 每次截图新建会话，并丢弃会话开始前的帧，避免把旧画面当成当前画面。
        session.StartCapture();
        Direct3D11CaptureFrame frame{nullptr};
        long long stamp = 0;
        while (true) {
            check(); frame = pool.TryGetNextFrame();
            if (frame) {
                stamp = frame.SystemRelativeTime().count();
                if (stamp >= start100ns) break;
                frame.Close(); frame = nullptr;
            }
            Sleep(5);
        }
        check();
        if (!same(g, geometry(hwnd))) throw std::runtime_error("geometry_changed");
        int width = g.client.right, height = g.client.bottom;
        int x = g.origin.x - g.bounds.left, y = g.origin.y - g.bounds.top;
        // 截图期间窗口移动、缩放或裁剪不一致就失败，不能交付坐标错位的PNG。
        auto size = frame.ContentSize();
        if (size.Width != g.bounds.right - g.bounds.left || size.Height != g.bounds.bottom - g.bounds.top
            || x < 0 || y < 0 || x + width > size.Width || y + height > size.Height
            || width <= 0 || height <= 0) throw std::runtime_error("capture_geometry_mismatch");
        auto access = frame.Surface().as<::Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess>();
        com_ptr<ID3D11Texture2D> source;
        check_hresult(access->GetInterface(__uuidof(ID3D11Texture2D), source.put_void()));
        D3D11_TEXTURE2D_DESC desc{}; source->GetDesc(&desc);
        desc.Width = width; desc.Height = height; desc.Usage = D3D11_USAGE_STAGING;
        desc.BindFlags = 0; desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ; desc.MiscFlags = 0;
        com_ptr<ID3D11Texture2D> staging;
        check_hresult(device->CreateTexture2D(&desc, nullptr, staging.put()));
        D3D11_BOX box{UINT(x), UINT(y), 0, UINT(x+width), UINT(y+height), 1};
        context->CopySubresourceRegion(staging.get(), 0, 0, 0, 0, source.get(), 0, &box);
        D3D11_MAPPED_SUBRESOURCE mapped{};
        while (true) {
            check();
            HRESULT hr = context->Map(staging.get(), 0, D3D11_MAP_READ, D3D11_MAP_FLAG_DO_NOT_WAIT, &mapped);
            if (hr == DXGI_ERROR_WAS_STILL_DRAWING) { Sleep(2); continue; }
            check_hresult(hr); break;
        }
        std::vector<BYTE> pixels(size_t(width)*height*4);
        BYTE lo = 255, hi = 0;
        for (int row = 0; row < height; ++row) {
            BYTE* dst = pixels.data() + size_t(row)*width*4;
            memcpy(dst, static_cast<BYTE*>(mapped.pData) + size_t(row)*mapped.RowPitch, size_t(width)*4);
            for (int col = 0; col < width; ++col) {
                for (int c = 0; c < 3; ++c) { lo = (std::min)(lo, dst[col*4+c]); hi = (std::max)(hi, dst[col*4+c]); }
                dst[col*4+3] = 255;
            }
        }
        context->Unmap(staging.get(), 0);
        check(); if (!same(g, geometry(hwnd))) throw std::runtime_error("geometry_changed");
        png(argv[2], pixels.data(), width, height); check();
        LARGE_INTEGER finished; QueryPerformanceCounter(&finished);
        long long end100ns = (finished.QuadPart / frequency.QuadPart) * 10000000LL
            + (finished.QuadPart % frequency.QuadPart) * 10000000LL / frequency.QuadPart;
        auto quality = hi < 5 ? "black_frame" : hi-lo < 3 ? "suspicious_frame" : "success";
        std::cout << "{\"status\":\"" << quality << "\",\"width\":" << width << ",\"height\":" << height
            << ",\"frame_qpc_100ns\":" << stamp << ",\"session_start_qpc_100ns\":" << start100ns
            << ",\"frame_age_ms\":" << (end100ns-stamp)/10000.0 << ",\"crop_x\":" << x << ",\"crop_y\":" << y
            << ",\"backend\":\"WGC-D3D11-BGRA8-client\",\"min_channel\":" << int(lo) << ",\"max_channel\":" << int(hi) << "}";
        frame.Close(); session.Close(); pool.Close(); if (cancel) CloseHandle(cancel);
        return 0;
    } catch (hresult_error const& e) {
        std::cout << "{\"status\":\"error\",\"error\":\"wgc_hresult\",\"hresult\":" << uint32_t(e.code()) << "}";
    } catch (std::exception const& e) {
        std::cout << "{\"status\":\"error\",\"error\":\"" << e.what() << "\"}";
    }
    return 1;
}
