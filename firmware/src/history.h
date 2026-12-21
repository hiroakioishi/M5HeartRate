// グラフ表示用の履歴バッファと、拍動間隔（IBI）から求める心拍変動（RMSSD）の計算。
#pragma once

#include <math.h>
#include <stdint.h>

// 固定長リングバッファ。at(0) が最も古い値、last() が最新の値。
template <typename T, int N>
class RingBuffer {
   public:
    void push(T v) {
        buf_[head_] = v;
        head_ = (head_ + 1) % N;
        if (count_ < N) ++count_;
    }
    int size() const { return count_; }
    static constexpr int capacity() { return N; }
    T at(int i) const { return buf_[(head_ - count_ + i + N) % N]; }
    T last(int k = 0) const { return at(count_ - 1 - k); }
    void clear() {
        head_ = 0;
        count_ = 0;
    }

   private:
    T buf_[N] = {};
    int head_ = 0;
    int count_ = 0;
};

// IBI の履歴では 0 を「途切れ」（指を離した、間隔が範囲外など）の印として使う。
// RMSSD = 連続する IBI の差の二乗平均の平方根。直近 window 個のうち、両方が有効な隣り合う組だけを使う。
template <int N>
float computeRmssd(const RingBuffer<uint16_t, N>& ibis, int window, int* pairsOut) {
    const int n = ibis.size() < window ? ibis.size() : window;
    double sum = 0;
    int pairs = 0;
    for (int i = ibis.size() - n + 1; i < ibis.size(); ++i) {
        const uint16_t a = ibis.at(i - 1);
        const uint16_t b = ibis.at(i);
        if (a == 0 || b == 0) continue;
        const double d = (double)b - (double)a;
        sum += d * d;
        ++pairs;
    }
    if (pairsOut) *pairsOut = pairs;
    return pairs > 0 ? (float)sqrt(sum / pairs) : 0.0f;
}
